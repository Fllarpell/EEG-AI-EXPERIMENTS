"""Session state machine. Wires config, data, UI, and LSL together."""

from __future__ import annotations

import logging
import random
from dataclasses import replace
from datetime import datetime
from typing import Optional

from core.config import BALANCED_PILOT_TASK_COUNT, MAX_PILOT_TASK_COUNT, PILOT_FIRST_TASK_ID, ExperimentConfig
from core.logger import attach_log_file, setup_logger
from hardware.devices import DeviceSession, open_eeg, open_eyetracker
from src.data_manager import DataManager, TaskPayload, TrialResult, task_condition
from src.machine_info import list_screens
from src.interaction_log import InteractionLog
from src.pilot_balance import mccabe_score, select_balanced_tasks
from src.lsl_manager import LSLManager, Marker, task_start_marker
from src.stimulus_format import ORIGIN_LABELS, displayed_label
from src.study_plan import (
    GAIA_IDS,
    GAIA_INTRO,
    attach_session,
    find_experiment,
    questions_for_session,
    save_answers,
)
from src.ui_manager import OperatorStopped, UIManager


class ExperimentAborted(Exception):
    """The session stopped before the last trial. The window must still close."""


class ExperimentRunner:
    """Runs one participant session.

    Managers can be injected. When they are omitted, the runner builds them
    from ``ExperimentConfig``, which is what ``main.py`` does.
    """

    def __init__(
        self,
        config: ExperimentConfig,
        data_manager: Optional[DataManager] = None,
        ui_manager: Optional[UIManager] = None,
        lsl_manager: Optional[LSLManager] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self._config = config
        self._logger = logger or setup_logger(
            "neuro_se",
            config.resolve_path(config.DATA_OUT_DIR),
        )
        self._started = False
        self._shutdown_done = False
        self._session_open = False
        self._project_window_open = False
        self._recording_open = False
        self._line_style = config.LINE_STYLE
        self._tasks_stamp = -1.0
        self._eeg: Optional[DeviceSession] = None
        self._gaze: Optional[DeviceSession] = None
        self.data_manager = data_manager or DataManager(config, self._logger)
        self.lsl_manager = lsl_manager or LSLManager(config.ENABLE_LSL, self._logger)
        # The task window waits until EyeLink setup is finished. Camera image
        # and calibration targets need the display to themselves.
        self.ui_manager = ui_manager

    def run(self) -> None:
        """Show the instructions, present every task, then close the window."""
        try:
            self._run_session()
        except OperatorStopped as exc:
            self._logger.info("%s", exc)
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        """Push the end marker once and close the window.

        Safe to call more than once. ``main.py`` calls it again from
        ``finally`` so a failure inside ``run`` cannot leave a fullscreen
        window open.
        """
        if self._shutdown_done:
            return
        self._shutdown_done = True
        if self._recording_open:
            self._logger.info('END recording')
            self._recording_open = False
        for device in (self._eeg, self._gaze):
            if device is None:
                continue
            try:
                device.stop()
            except Exception:
                self._logger.exception("Failed to stop a hardware reader.")
        try:
            if self._started and self.lsl_manager is not None:
                self.lsl_manager.push_marker(Marker.EXP_END.value)
        except Exception:
            self._logger.exception("Failed to push the experiment_end marker.")
        finally:
            try:
                if self.ui_manager is not None:
                    self.ui_manager.close()
            finally:
                if self._project_window_open:
                    self._logger.info('END project-window')
                    self._project_window_open = False
                if self._session_open:
                    self._logger.info('END session')
                    self._session_open = False

    def _run_session(self) -> None:
        session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        data_dir = self._config.resolve_path(self._config.DATA_OUT_DIR)
        experiment_id = self._config.EXPERIMENT_ID
        if experiment_id:
            hardware_dir = data_dir / "studies" / experiment_id / "sessions" / session_id
        else:
            hardware_dir = data_dir / "hardware" / session_id
        session_log = hardware_dir / "experiment.log"
        attach_log_file(self._logger, session_log)
        copy_trials = getattr(self.data_manager, "use_session_copy", None)
        if copy_trials is not None:
            copy_trials(hardware_dir / "trials.csv")
        self._logger.info(
            "BEGIN session id=%s experiment=%s eeg=%s gaze=%s log=%s hardware=%s",
            session_id,
            experiment_id or "-",
            "dummy" if self._config.USE_DUMMY_EEG else "live",
            "dummy" if self._config.USE_DUMMY_EYETRACKER else "live",
            session_log,
            hardware_dir,
        )
        self._session_open = True
        self._logger.info("Session %s starting.", session_id)
        self._logger.info(
            "EEG: %s -> %s",
            "заглушка" if self._config.USE_DUMMY_EEG else f"RDA {self._config.EEG_HOST}:{self._config.EEG_PORT}",
            hardware_dir / "eeg",
        )
        self._logger.info(
            "Gaze: %s -> %s",
            "заглушка" if self._config.USE_DUMMY_EYETRACKER else f"EyeLink {self._config.EYELINK_HOST}",
            hardware_dir / "gaze",
        )
        self._logger.info("Журнал: %s", session_log)
        self._logger.info("Ответы: %s", hardware_dir / "trials.csv")
        tasks = self._session_tasks()
        self._eeg = open_eeg(
            use_dummy=self._config.USE_DUMMY_EEG,
            enable_lsl=self._config.ENABLE_LSL,
            output_dir=hardware_dir / "eeg",
            host=self._config.EEG_HOST,
            port=self._config.EEG_PORT,
            logger=self._logger,
        )
        screen_size = self._config.WINDOW_SIZE
        if not self._config.USE_DUMMY_EYETRACKER:
            screens = list_screens()
            if screens:
                display = screens[0]
                screen_size = (display.get("pixel_width", display["width"]),
                               display.get("pixel_height", display["height"]))
            else:
                self._logger.warning("Display detection failed; EyeLink setup size=%s", screen_size)
        self._gaze = open_eyetracker(
            use_dummy=self._config.USE_DUMMY_EYETRACKER,
            enable_lsl=self._config.ENABLE_LSL,
            output_dir=hardware_dir / "gaze",
            host=self._config.EYELINK_HOST,
            edf_name=session_id,
            screen_size=screen_size,
            logger=self._logger,
        )
        self._prepare_device('eeg-setup', self._eeg)
        self._prepare_device('eyelink-setup', self._gaze)
        if self.ui_manager is None:
            self.ui_manager = UIManager(self._config, self._logger)
        self._logger.info('BEGIN project-window')
        self._project_window_open = True
        behavior = InteractionLog(hardware_dir / "behavior" / "interactions.jsonl", self._logger)
        self.ui_manager.attach_behavior(behavior, self.lsl_manager.push_marker)
        self._tasks_stamp = self._tasks_mtime()
        if self._config.EXPERIMENT_ID:
            attach_session(
                self._config.resolve_path("."),
                self._config.EXPERIMENT_ID,
                session_id,
                hardware_dir,
            )
        self._logger.info("Task layout=sidebar")
        self._wait_for_start(session_id, len(tasks))
        self._logger.info('BEGIN recording')
        self._recording_open = True
        try:
            self._eeg.start()
            self._gaze.start()
            self.lsl_manager.push_marker(Marker.EXP_START.value)
            self._started = True
        except Exception:
            self._logger.exception("Could not start recording.")
            raise
        self.ui_manager.set_line_style(self._line_style)
        completed: list[str] = []
        while True:
            if self._config.PILOT_TASK_COUNT is None:
                latest = self._reload_tasks()
                if latest is not None:
                    tasks = latest
            remaining = [task for task in tasks if task.task_id not in completed]
            if not remaining:
                break
            task = remaining[0]
            index = len(completed) + 1
            total = len(completed) + len(remaining)
            if index == 1:
                self.ui_manager.set_behavior_context("task", task.task_id)
                self.ui_manager.show_inter_trial_interval(self._gaze.poll_events)
            self._logger.info("Trial %d/%d: %s", index, total, task.task_id)
            self._run_trial(session_id, task, len(remaining) == 1, index, total)
            completed.append(task.task_id)
            self.ui_manager.show_inter_trial_interval(self._gaze.poll_events)
        self._run_questionnaire(session_id)
        self._logger.info("Session %s complete.", session_id)

    def _session_tasks(self) -> list[TaskPayload]:
        tasks = self.data_manager.load_tasks()
        count = self._config.PILOT_TASK_COUNT
        if count is None:
            return tasks

        by_id = {task.task_id: task for task in tasks}
        if len(by_id) != len(tasks) or PILOT_FIRST_TASK_ID not in by_id:
            raise ValueError(f"Pilot tasks need unique IDs and warm-up {PILOT_FIRST_TASK_ID}.")
        if count == BALANCED_PILOT_TASK_COUNT:
            selected = select_balanced_tasks(tasks, by_id[PILOT_FIRST_TASK_ID])
            self._logger.info("Pilot task order: %s", ", ".join(task.task_id for task in selected))
            for task in selected:
                self._logger.info(
                    "Pilot balance task=%s bug=%s mccabe=%d badge=%s",
                    task.task_id, task.has_bug, mccabe_score(task.code_text), task.label_text,
                )
            return selected

        first = by_id.pop(PILOT_FIRST_TASK_ID)
        maximum = min(MAX_PILOT_TASK_COUNT, len(by_id) - 1)
        if not 1 <= count <= maximum:
            raise ValueError(f"Expected 1–{maximum} random pilot tasks, got {count}.")
        selected = [first, *random.sample(list(by_id.values()), count)]
        self._logger.info("Pilot task order: %s", ", ".join(task.task_id for task in selected))
        labels = list(ORIGIN_LABELS.values())
        badges = labels * (len(selected) // 2)
        if len(selected) % 2:
            badges.append(random.choice(labels))
        random.shuffle(badges)
        self._logger.info(
            "Pilot badges: %s",
            ", ".join(f"{task.task_id}={badge}" for task, badge in zip(selected, badges, strict=True)),
        )
        return [
            replace(
                task,
                show_label=True,
                label_text=badge,
                condition=task_condition(task.origin, task.difficulty, True, task.has_bug),
            )
            for task, badge in zip(selected, badges, strict=True)
        ]

    def _prepare_device(self, phase: str, device: DeviceSession) -> None:
        self._logger.info('BEGIN %s', phase)
        try:
            device.prepare()
        except Exception:
            self._logger.exception('%s failed', phase)
            self._logger.info('END %s status=failed', phase)
            raise
        self._logger.info('END %s status=ok', phase)

    def _wait_for_start(self, session_id: str, task_count: int) -> None:
        del task_count
        self.ui_manager.begin_tour()
        self.ui_manager.clear_keyboard_buffer()
        while True:
            self.ui_manager.set_behavior_context("instruction", "")
            self.ui_manager.draw()
            pressed = self.ui_manager.poll_keystrokes()
            if any(item["key_name"] == "space" for item in pressed):
                if not self.ui_manager.advance_tour():
                    self._logger.info(
                        "Operator started session %s (%s).",
                        session_id,
                        self._line_style,
                    )
                    return

    def _run_questionnaire(self, session_id: str) -> None:
        root = self._config.resolve_path(".")
        experiment_id = self._config.EXPERIMENT_ID
        experiment = find_experiment(root, experiment_id) if experiment_id else None
        if experiment_id and experiment is None:
            self._logger.info("Questionnaire card %s was not found. Using the default set.", experiment_id)
        questions, source = questions_for_session(root, experiment)
        participant_id = str((experiment or {}).get("participant_id", ""))
        store_id = experiment_id or "default"
        self._logger.info(
            "BEGIN questionnaire participant=%s source=%s questions=%d",
            participant_id or store_id,
            source,
            len(questions),
        )
        self.ui_manager.set_behavior_context("questionnaire", "")
        self._show_questionnaire_intro(
            "Все задания завершены. Спасибо! Осталось заполнить короткий опросник.\n\n"
            "Пожалуйста, нажмите пробел, чтобы перейти к вопросам."
        )
        answers = []
        for index, question in enumerate(questions, start=1):
            question_id = question["question_id"]
            self.ui_manager.set_behavior_context("questionnaire", question_id)
            if question_id == GAIA_IDS[0]:
                self._show_questionnaire_intro(GAIA_INTRO)
            self.ui_manager.begin_question(
                question["prompt"],
                question["options"],
                index,
                len(questions),
                allow_text=question["answer_type"] in ("text", "choice_or_text"),
                dropdown=question["answer_type"] == "dropdown",
                scale=question_id in GAIA_IDS,
            )
            answer = None
            choice = None
            while answer is None:
                self.ui_manager.draw_question()
                self._gaze.poll_events()
                pressed = self.ui_manager.poll_keystrokes()
                choice = self.ui_manager.take_question_choice(pressed)
                if choice is not None:
                    answer = question["options"][choice]
                else:
                    answer = self.ui_manager.take_question_text()
            answer_type = "choice" if choice is not None else "text"
            if question["answer_type"] == "dropdown":
                answer_type = "dropdown"
            record = {
                "question_id": question_id,
                "prompt": question["prompt"],
                "answer_type": answer_type,
                "choice_index": choice,
                "choice_text": answer,
            }
            if question["answer_type"] == "dropdown" and answer.isdecimal():
                record["answer_value"] = int(answer)
            elif question_id in GAIA_IDS and choice is not None:
                record["answer_value"] = choice + 1
            answers.append(record)
        path = save_answers(root, store_id, participant_id, session_id, answers, source)
        self._logger.info("END questionnaire path=%s", path)

    def _show_questionnaire_intro(self, message: str) -> None:
        self.ui_manager.show_wait_screen(message)
        self.ui_manager.clear_keyboard_buffer()
        while True:
            self.ui_manager.draw_wait_frame()
            self._gaze.poll_events()
            if any(item["key_name"] == "space" for item in self.ui_manager.poll_keystrokes()):
                return

    def _show_start_screen(self, task_count: int) -> None:
        message = (
            f"{self._config.INSTRUCTION_TEXT}\n\n"
            f"Заданий: {task_count}."
        )
        self.ui_manager.show_wait_screen(message)

    def _run_trial(
        self,
        session_id: str,
        task: TaskPayload,
        is_last: bool,
        index: int,
        total: int,
    ) -> None:
        from psychopy import core

        image_path = None
        if task.image_path:
            image_path = self._config.resolve_path(task.image_path)
        button_text = self._config.FINISH_BUTTON_TEXT if is_last else self._config.BUTTON_TEXT
        self.ui_manager.set_line_style(self._line_style)
        self.ui_manager.set_progress(index, total)
        self.ui_manager.set_behavior_context("task", task.task_id)
        self.ui_manager.prepare_task_screen(
            code_text=task.code_text,
            stimulus_type=task.stimulus_type,
            image_path=image_path,
            show_label=self._config.PILOT_TASK_COUNT is None or task.show_label,
            label_text=displayed_label(task.origin, task.label_text),
            button_text=button_text,
        )
        self.ui_manager.show_badge_intro(self._gaze.poll_events)
        # Flip once so TASK_START marks visual onset, not the previous frame.
        # The behavioral clock starts on that same onset. The loop has no
        # deadline: only Next ends the trial. The operator stops the process
        # from the session page.
        self.ui_manager.draw()
        self.lsl_manager.push_marker(task_start_marker(task.task_id, task.origin))
        trial_clock = core.Clock()
        self.ui_manager.sync_keyboard_clock(trial_clock)
        self.ui_manager.clear_keyboard_buffer()
        self._tasks_stamp = self._tasks_mtime()

        while True:
            self.ui_manager.draw()
            task = self._sync_open_task(task, index, total, is_last)
            self.ui_manager.set_behavior_context("task", task.task_id)
            self._gaze.poll_events()
            self.ui_manager.poll_keystrokes()
            if self.ui_manager.check_next_clicked():
                self.lsl_manager.push_marker(Marker.TASK_END.value)
                result = TrialResult(
                    session_id=session_id,
                    task_id=task.task_id,
                    final_input=self.ui_manager.get_user_input(),
                    total_duration_sec=float(trial_clock.getTime()),
                    keystroke_log=self.ui_manager.collect_keystroke_log(),
                    line_style=self._line_style,
                )
                self.data_manager.save_trial_result(result, task)
                break

    def _tasks_path(self):
        return self._config.resolve_path(self._config.TASKS_FILE)

    def _tasks_mtime(self) -> float:
        try:
            return self._tasks_path().stat().st_mtime
        except OSError:
            return -1.0

    def _reload_tasks(self):
        """Read tasks.json. A half-written edit keeps the list already on screen."""
        try:
            return self.data_manager.load_tasks()
        except Exception:
            self._logger.warning("tasks.json is not ready. The open task stays as it is.")
            return None

    def _live_task_count(self, task_count: int) -> int:
        stamp = self._tasks_mtime()
        if stamp == self._tasks_stamp:
            return task_count
        self._tasks_stamp = stamp
        loaded = self._reload_tasks()
        if loaded is None or len(loaded) == task_count:
            return task_count
        self._show_start_screen(len(loaded))
        return len(loaded)

    def _sync_open_task(
        self,
        task: TaskPayload,
        index: int,
        total: int,
        is_last: bool,
    ) -> TaskPayload:
        """If the editor saved this task, redraw it without clearing the answer."""
        if self._config.PILOT_TASK_COUNT is not None:
            return task
        stamp = self._tasks_mtime()
        if stamp == self._tasks_stamp:
            return task
        self._tasks_stamp = stamp
        loaded = self._reload_tasks()
        if not loaded:
            return task
        fresh = next((item for item in loaded if item.task_id == task.task_id), None)
        if fresh is None:
            return task
        self.ui_manager.set_progress(index, max(total, len(loaded)))
        changed = (
            fresh.code_text,
            fresh.stimulus_type,
            fresh.image_path,
            fresh.origin,
            fresh.label_text,
        ) != (
            task.code_text,
            task.stimulus_type,
            task.image_path,
            task.origin,
            task.label_text,
        )
        if changed:
            image_path = self._config.resolve_path(fresh.image_path) if fresh.image_path else None
            button_text = self._config.FINISH_BUTTON_TEXT if is_last else self._config.BUTTON_TEXT
            self.ui_manager.update_task_content(
                code_text=fresh.code_text,
                stimulus_type=fresh.stimulus_type,
                image_path=image_path,
                show_label=True,
                label_text=displayed_label(fresh.origin, fresh.label_text),
                button_text=button_text,
            )
            self._logger.info("Updated open task %s from the editor.", fresh.task_id)
        return fresh
