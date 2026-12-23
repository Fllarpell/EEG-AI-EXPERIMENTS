"""PsychoPy window, stimuli, and keyboard capture.

The code viewport is either an image (the study default) or a numbered
text field. Both are created once. A trial only switches which one is drawn,
so the answer box, the Next button, and the keystroke clock stay put.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from queue import Empty, SimpleQueue
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.config import ExperimentConfig
from src.interaction_log import InteractionLog, key_action, marker_for
from src.machine_info import collect, is_fullscreen, list_screens, map_pointer, window_geometry
from src.stimulus_format import (
    bracket_paint,
    fit_within,
    CodeRow,
    clamp_scroll,
    wrap_code,
    format_numbered_code,
    image_pixel_size,
    parse_reported_lines,
    source_lines,
    write_solid_png,
)

class OperatorStopped(Exception):
    """The operator requested a session shutdown."""


_TOUR_INTRO = (
    "Уважаемый участник! Спасибо, что согласились ознакомиться с нашим исследованием.\n\n"
    "Вам предстоит читать фрагменты кода и отмечать строки, в которых вы заметите ошибки. "
    "Ошибок может не быть. Если ошибок не нашли, оставьте поле ответа пустым. "
    "Время на задания не ограничено. Пожалуйста, работайте в удобном для вас темпе.\n\n"
    "Во время эксперимента мы собираем ответы, время выполнения, нажатия клавиш и действия мышью. "
    "На стенде также записываются активность мозга с помощью ЭЭГ и движения глаз с помощью айтрекера.\n\n"
    "Данные исследования будут обработаны в обезличенном виде.\n\n"
    "Участие добровольное. Если у вас есть вопросы, вы хотите отказаться или прекратить участие, "
    "пожалуйста, сообщите об этом оператору.\n\n"
    "Нажимая пробел, вы подтверждаете, что согласны участвовать и разрешаете собирать и использовать "
    "перечисленные данные для этого исследования. На следующем экране мы подробно покажем, "
    "как устроено задание."
)
_TOUR_DEMO = "def add(left, right):\n    return left + right\n"
_TOUR_PAGES = (
    ("", "Перед вами пример экрана задания. Слева расположен код, справа — инструкция, "
         "поле для ответа и кнопка перехода. Мы покажем каждую часть отдельно. "
         "Пожалуйста, нажимайте пробел, когда будете готовы читать дальше."),
    ("code", "Здесь показан фрагмент кода. Цифры слева — это номера строк. "
             "Внимательно прочитайте код и запомните номера строк, в которых заметите ошибки. "),
    ("badge", "В этой области указано, кем написан код (Человеком или искусственным интеллектом).\n\n"
              "Сначала подпись появится на отдельном экране, затем переместится в угол. Пожалуйста, оценивайте сам код."),
    ("prompt", "Здесь написано, в каком виде нужно дать ответ. Если вы обнаружили ошибки "
               "в нескольких строках, укажите номера и диапазоны через запятую, например 3, 7-9. Если ошибок нет, оставьте поле пустым."),
    ("answer", "Щёлкните по белому полю и введите номера строк с ошибками. "
               "Чтобы исправить ввод, нажмите Backspace."),
    ("next", "Когда закончите, нажмите «Следующее задание», чтобы отправить ответ. "
             "На последнем задании эта кнопка называется «Завершить». "
             "Вы можете проверять свой ответ столько, сколько вам нужно."),
    ("fixation", "Перед первым заданием и между заданиями вы увидите пустой серый экран. "
                 "Затем в центре появится такой белый плюс. Пожалуйста, смотрите в его центр, "
                 "пока он не исчезнет.\n\n"
                 "Нажмите пробел, чтобы продолжить."),
    ("", "Туториал завершён. Спасибо, что прочитали инструкцию. "
         "Пожалуйста, нажмите пробел, когда будете готовы начать."),
)
_TOUR_CAPTION_RED = (1, -0.12, -0.12)
_QUESTION_PAGE_SIZE = 7
_MOUSE_BUTTONS = ("left", "middle", "right")
_CODE_VERTICAL_PADDING = 0.015
_CODE_OUTER_GAP = 0.016
_CODE_SIDEBAR_GAP = 0.028
_RENDERED_CODE_FONT_PX = 30  # Font used by tools/render_code_images.py.


class UIManager:
    """Owns the PsychoPy window and the stimuli reused across trials."""

    def __init__(self, config: ExperimentConfig, logger: logging.Logger) -> None:
        self._config = config
        self._logger = logger.getChild("ui")
        self._closed = False
        self._core: Any = None
        self._event: Any = None
        self.win: Any = None
        self.keyboard: Any = None
        self.code_stim: Any = None
        self.code_image: Any = None
        self.badge_box: Any = None
        self.badge_stim: Any = None
        self.prompt_stim: Any = None
        self.input_box: Any = None
        self.next_button: Any = None
        self.code_panel: Any = None
        self.progress_stim: Any = None
        self.run_stims: List[Any] = []
        self.guide_stims: List[Any] = []
        self._guide_count = 0
        self.button_label: Any = None
        self._show_image = False
        self._show_badge = False
        self._line_style = "mono"
        self._run_count = 0
        self._code_layout = config.CODE_LAYOUT if config.CODE_LAYOUT in ("fit", "scroll") else "fit"
        self._rows: List[CodeRow] = []
        self._scroll = 0
        self._capacity = 1
        self._visible_rows: List[CodeRow] = []
        self._view_changed = False
        self._compact_code = False
        self._image_offset = 0.0
        self._painted_lines = []
        self._bracket_guides = []
        self._task: Optional[Dict[str, Any]] = None
        self._wait_message = ""
        self._show_fixation_demo = False
        self._mode = "wait"
        self._laid_out_size: Optional[Tuple[int, int]] = None
        self._question_options: List[str] = []
        self._question_has_text = False
        self._question_scale = False
        self._question_dropdown = False
        self._dropdown_open = False
        self._dropdown_offset = 0
        self._visible_option_count = 0
        self._option_boxes: List[Any] = []
        self._option_labels: List[Any] = []
        self._pending_choice: Optional[int] = None
        self._keystroke_log: List[Dict[str, Any]] = []
        self._live_keys: List[Tuple[Any, Dict[str, Any]]] = []
        self._next_press: Optional[Tuple[float, float]] = None
        self._behavior: Optional[InteractionLog] = None
        self._marker_sink: Optional[Any] = None
        self._next_display_check = 0.0
        self._display_requests: SimpleQueue[str] = SimpleQueue()
        self._geom: Dict[str, Any] = {}
        self._bx_phase = "startup"
        self._bx_task = ""
        self._mouse_buttons = [False, False, False]
        self._mouse_pos: Optional[Tuple[float, float]] = None
        self._last_answer = ""
        self._released_ids: set = set()
        self._tour_index = 0
        self._awaiting_consent = False
        self._tour_highlight: Any = None
        self._tour_caption_box: Any = None
        self._tour_caption: Any = None
        self._tour_target = ""

        core, event, visual, keyboard = _load_psychopy()
        self._core = core
        self._event = event
        try:
            _quiet_psychopy_console()
            self._visual = visual
            screens = list_screens()
            initial_size = config.WINDOW_SIZE
            if screens:
                initial_size = (min(initial_size[0], screens[0]["width"]),
                                min(initial_size[1], int(screens[0]["height"] * 0.9)))
            self.win = visual.Window(
                size=initial_size,
                fullscr=False,
                color=config.BG_COLOR,
                colorSpace="rgb",
                units=config.UNITS,
                allowGUI=True,
                title="Neuro-SE",
                winType="pyglet",
            )
            self.win.mouseVisible = True
            self._set_resizable(True)
            self._release_escape_from_psychopy_quit()
            self.keyboard = keyboard.Keyboard()
            placeholder = self._write_placeholder()

            self.code_stim = visual.TextStim(
                self.win,
                text="",
                font=config.FONT_CODE,
                color=config.CODE_COLOR,
                height=config.CODE_LETTER_HEIGHT,
                units=config.UNITS,
                wrapWidth=1.0,
                anchorHoriz="left",
                anchorVert="top",
                alignText="left",
                autoLog=False,
            )
            self.code_panel = visual.Rect(
                self.win,
                width=1.2,
                height=0.6,
                units=config.UNITS,
                fillColor=config.BG_COLOR,
                lineColor=(-0.45, -0.45, -0.45),
                lineWidth=2,
                autoLog=False,
            )
            self.progress_stim = visual.TextStim(
                self.win,
                text="",
                font=config.FONT_UI,
                color=(0.85, 0.85, 0.85),
                height=0.028,
                units=config.UNITS,
                anchorHoriz="left",
                anchorVert="center",
                alignText="left",
                autoLog=False,
            )
            self.code_image = visual.ImageStim(
                self.win,
                image=str(placeholder),
                units=config.UNITS,
                pos=(0, 0.08),
                size=(0.2, 0.2),
                interpolate=True,
                autoLog=False,
            )
            self.badge_box = visual.Rect(
                self.win,
                width=0.62,
                height=0.06,
                units=config.UNITS,
                fillColor=config.BADGE_FILL_COLOR,
                lineColor=None,
                autoLog=False,
            )
            self.badge_stim = visual.TextStim(
                self.win,
                text="",
                font=config.FONT_UI,
                color=config.BADGE_TEXT_COLOR,
                height=0.026,
                units=config.UNITS,
                anchorHoriz="center",
                anchorVert="center",
                alignText="center",
                wrapWidth=0.58,
                autoLog=False,
            )
            self.prompt_stim = visual.TextStim(
                self.win,
                text=config.PROMPT_TEXT,
                font=config.FONT_UI,
                color=config.PROMPT_COLOR,
                height=config.PROMPT_LETTER_HEIGHT,
                units=config.UNITS,
                wrapWidth=1.0,
                anchorHoriz="left",
                anchorVert="center",
                alignText="left",
                autoLog=False,
            )
            self.input_box = visual.TextBox2(
                self.win,
                text="",
                font=config.FONT_CODE,
                letterHeight=config.CODE_LETTER_HEIGHT,
                size=(1.0, 0.11),
                units=config.UNITS,
                color=config.INPUT_TEXT_COLOR,
                fillColor=config.INPUT_FILL_COLOR,
                borderColor="white",
                borderWidth=2,
                alignment="left",
                editable=True,
                placeholder=config.INPUT_PLACEHOLDER,
                autoLog=False,
            )
            # ButtonStim draws with bold Arvo, which has no Cyrillic glyphs,
            # so the label is a separate TextStim in the same face as the prompt.
            self.next_button = visual.ButtonStim(
                self.win,
                text="",
                font=config.FONT_UI,
                bold=False,
                letterHeight=0.024,
                size=(0.56, 0.11),
                units=config.UNITS,
                color=config.BUTTON_TEXT_COLOR,
                fillColor=(-0.05, 0.12, 0.38),
                borderColor="white",
                borderWidth=2,
                autoLog=False,
            )
            self._tour_highlight = visual.Rect(
                self.win,
                width=0.2,
                height=0.2,
                units=config.UNITS,
                fillColor=None,
                lineColor="red",
                lineWidth=4,
                autoLog=False,
            )
            self._fixation_cross = [
                visual.Rect(self.win, width=width, height=height, units=config.UNITS,
                            fillColor="white", lineColor=None, autoLog=False)
                for width, height in ((0.024, 0.004), (0.004, 0.024))
            ]
            self._tour_caption_box = visual.Rect(
                self.win,
                width=1.15,
                height=0.16,
                units=config.UNITS,
                fillColor=(-0.55, -0.55, -0.55),
                lineColor=(0.35, 0.35, 0.35),
                lineWidth=2,
                autoLog=False,
            )
            self._tour_caption = visual.TextStim(
                self.win,
                text="",
                font=config.FONT_UI,
                color=(0.9, 0.9, 0.9),
                height=0.026,
                units=config.UNITS,
                wrapWidth=1.05,
                anchorHoriz="center",
                anchorVert="center",
                alignText="center",
                autoLog=False,
            )
            self.button_label = visual.TextStim(
                self.win,
                text=config.BUTTON_TEXT,
                font=config.FONT_UI,
                color=config.BUTTON_TEXT_COLOR,
                height=0.024,
                units=config.UNITS,
                anchorHoriz="center",
                anchorVert="center",
                alignText="center",
                wrapWidth=0.52,
                autoLog=False,
            )
            self._line_style = config.LINE_STYLE if config.LINE_STYLE in ("mono", "rainbow") else "mono"
            self._pointer_style = ""
            self._apply_task_layout()
            self._install_next_handler()
            self._release_writing_cursor()
            self._sync_pointer()
            self._fit_drawable()
            self.win.flip()
            if config.FULLSCREEN:
                self.set_fullscreen(True)
            if os.environ.get("NEURO_SE_DISPLAY_PIPE") == "1":
                threading.Thread(target=self._read_display_requests, daemon=True).start()
        except Exception:
            self._logger.exception("Failed to build the PsychoPy window.")
            self.close()
            raise

        self._logger.info(
            "Window ready (%s, fullscreen=%s).",
            self._current_size(),
            is_fullscreen(self.win),
        )

    def prepare_task_screen(
        self,
        code_text: str,
        stimulus_type: str,
        image_path: Optional[Path],
        show_label: bool,
        label_text: str,
        button_text: str,
    ) -> None:
        """Show one snippet, either as a picture or as numbered text.

        The trial does not end on a timer.
        """
        self._reset_code_position()
        self._task = {
            "code_text": code_text,
            "stimulus_type": stimulus_type,
            "image_path": image_path,
            "show_label": show_label,
            "label_text": label_text,
            "button_text": button_text,
        }
        self._mode = "task"
        self._paint_task()
        self.input_box.placeholder = self._config.INPUT_PLACEHOLDER
        self.input_box.clear()
        self.input_box.hasFocus = True
        self._arm_next_button()

    def refresh_view(self) -> None:
        """Redraw the current snippet after a style change or a resize.

        The answer already typed in the box stays put.
        """
        if self._mode not in ("task", "tour") or self._task is None:
            return
        self._paint_task()

    def update_task_content(
        self,
        code_text: str,
        stimulus_type: str,
        image_path: Optional[Path],
        show_label: bool,
        label_text: str,
        button_text: str,
    ) -> None:
        """Replace the snippet on screen. The answer box is not cleared."""
        if self._task is None:
            return
        if (self._task["code_text"], self._task["stimulus_type"], self._task["image_path"]) != (
            code_text, stimulus_type, image_path
        ):
            self._reset_code_position()
        self._task["code_text"] = code_text
        self._task["stimulus_type"] = stimulus_type
        self._task["image_path"] = image_path
        self._task["show_label"] = show_label
        self._task["label_text"] = label_text
        self._task["button_text"] = button_text
        self._mode = "task"
        self._paint_task()

    def _read_display_requests(self) -> None:
        with os.fdopen(os.dup(sys.stdin.fileno()), encoding="ascii") as pipe:
            for command in pipe:
                command = command.strip()
                if command in ("fullscreen", "windowed", "code-fit", "code-scroll", "stop"):
                    self._display_requests.put(command)

    def set_fullscreen(self, enabled: bool) -> None:
        """Activate the stimulus on the GUI thread, including an already-open window."""
        handle = self.win.backend.winHandle
        if sys.platform == "win32":
            from ctypes import windll, wintypes

            hwnd = wintypes.HWND(handle._hwnd)
            if windll.user32.IsIconic(hwnd):
                windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        handle.activate()
        if enabled != is_fullscreen(self.win):
            cocoa = getattr(handle, "_nswindow", None)
            if cocoa is not None:
                # A native fullscreen Space keeps normal app switching available.
                cocoa.toggleFullScreen_(None)
            else:
                self.win.fullscr = enabled
            handle.activate()
        if sys.platform == "win32":
            # Bring the stimulus into view even if Windows reserves keyboard focus
            # for the browser. Do not leave an always-on-top window over the console.
            user = windll.user32
            user.GetForegroundWindow.restype = wintypes.HWND
            if user.GetForegroundWindow() != hwnd.value:
                flags = 0x0001 | 0x0002 | 0x0040  # NOSIZE | NOMOVE | SHOWWINDOW
                for order in (-1, -2):  # HWND_TOPMOST, then HWND_NOTOPMOST
                    user.SetWindowPos(hwnd, wintypes.HWND(order), 0, 0, 0, 0, flags)
                handle.activate()
            self._logger.info("PsychoPy foreground=%s", user.GetForegroundWindow() == hwnd.value)
        self._laid_out_size = None
        self._next_display_check = 0.0
        self._logger.info("Operator requested fullscreen=%s for PsychoPy", enabled)

    def toggle_fullscreen(self) -> bool:
        if self.win is None:
            return False
        enabled = not is_fullscreen(self.win)
        self.set_fullscreen(enabled)
        return enabled

    def set_code_layout(self, layout: str) -> None:
        """``fit`` puts every line on screen. ``scroll`` keeps a readable size.

        The answer box is left as the participant typed it.
        """
        if layout not in ("fit", "scroll") or layout == self._code_layout:
            return
        self._code_layout = layout
        self._reset_code_position()
        self._logger.info("Code layout=%s", layout)
        self.refresh_view()

    def _reset_code_position(self) -> None:
        self._rows = []
        self._scroll = 0
        self._image_offset = 0.0

    def set_line_style(self, style: str) -> None:
        """``mono`` is one color. ``rainbow`` colors bracket pairs like the editor plugin."""
        if style not in ("mono", "rainbow"):
            raise ValueError("line style must be 'mono' or 'rainbow'.")
        self._line_style = style

    def set_progress(self, index: int, total: int) -> None:
        self.progress_stim.text = f"Задание {index} из {total}"

    def begin_form(self, prompt: str, button_text: str) -> None:
        """Ask one intake question in the same answer box used for line numbers."""
        self._mode = "form"
        self._show_image = False
        self._show_badge = False
        self._apply_form_layout()
        self.code_stim.text = prompt
        self.next_button.text = ""
        if self.button_label is not None:
            self.button_label.text = button_text
        self.input_box.clear()
        self.input_box.hasFocus = True
        self._arm_next_button()

    def show_wait_screen(self, message: str, *, fixation_demo: bool = False) -> None:
        """Center an instruction. Task chrome is not drawn."""
        self._mode = "wait"
        self._wait_message = message
        self._show_fixation_demo = fixation_demo
        self._show_image = False
        self._show_badge = False
        self._run_count = 0
        aspect = self._aspect_ratio()
        self.code_stim.anchorHoriz = "center"
        self.code_stim.anchorVert = "center"
        self.code_stim.alignText = "center"
        self.code_stim.pos = (0, -0.26 if fixation_demo else 0)
        self.code_stim.wrapWidth = max(0.4, aspect * 0.72)
        self.code_stim.height = self._config.PROMPT_LETTER_HEIGHT
        self.code_stim.text = message
        self.code_stim.color = _TOUR_CAPTION_RED if fixation_demo else self._config.CODE_COLOR
        max_height = (0.38 if fixation_demo else 0.85) * self._text_pixel_height()
        while self.code_stim.boundingBox[1] > max_height:
            self.code_stim.height *= 0.9
            self.code_stim.setText()
        self.input_box.hasFocus = False
        self._laid_out_size = self._current_size()

    def draw_wait_frame(self) -> None:
        """Flip the instruction screen."""
        self._fit_drawable()
        if self._current_size() != self._laid_out_size and self._wait_message:
            self.show_wait_screen(self._wait_message, fixation_demo=self._show_fixation_demo)
        if self._show_fixation_demo:
            for bar in self._fixation_cross:
                bar.draw()
            self._tour_highlight.pos = (0, 0)
            self._tour_highlight.width = 0.072
            self._tour_highlight.height = 0.072
            self._tour_highlight.draw()
        self.code_stim.draw()
        self._sync_pointer()
        self._flip()

    def draw_form_frame(self) -> None:
        """Flip an intake question plus the answer box."""
        self._fit_drawable()
        self.code_stim.draw()
        self.input_box.hasFocus = True
        self.input_box.draw()
        self.next_button.draw()
        if self.button_label is not None:
            self.button_label.draw()
        self._flip()

    def draw(self) -> None:
        """Draw the current snippet, the badge if this trial has one, and flip."""
        if self._mode == "wait":
            self.draw_wait_frame()
            return
        self._fit_drawable()
        if self._current_size() != self._laid_out_size:
            self.refresh_view()
            if self._mode == "tour":
                self._place_tour_overlay()
        self.code_panel.draw()
        self.progress_stim.draw()
        if self._show_image:
            self._draw_code_image()
        elif self._compact_code:
            self.code_image.draw()
        else:
            for stim in self.guide_stims[:self._guide_count]:
                stim.draw()
            for stim in self.run_stims[:self._run_count]:
                stim.draw()
        if self._view_changed and self._mode == "task":
            self._view_changed = False
            page = self._visible_rows
            self.win.callOnFlip(
                self._emit_action, kind="code_page", region="code", action="show",
                text=f"{self._code_layout} {self._scroll + 1}",
                extra=f"lines={page[0].line + 1}-{page[-1].line + 1} first_offset={page[0].start}",
            )
        if self._show_badge:
            self.badge_box.draw()
            self.badge_stim.draw()
        self.prompt_stim.draw()
        self.input_box.hasFocus = self._mode == "task"
        self.input_box.draw()
        self.next_button.draw()
        if self.button_label is not None:
            self.button_label.draw()
        if self._mode == "tour":
            self._draw_tour_overlay()
        self._sync_pointer()
        self._flip()

    def _sync_pointer(self) -> None:
        """Arrow on the task, a writing mark only over the answer, a hand on Next.

        The window's hidden text view would otherwise show a writing cursor
        over the whole screen.
        """
        if self.win is None:
            return
        style = "arrow"
        if self._mode == "task" or (self._mode == "question" and self._question_has_text):
            pointer = getattr(self.win, "_mouse", None)
            pos = None if pointer is None else pointer.getPos()
            if pos is not None and self._pointer_over(self.input_box, pos):
                style = "ibeam"
            elif pos is not None and (self._pointer_over(self.next_button, pos)):
                style = "hand"
        if style == self._pointer_style:
            return
        self._apply_pointer_style(style)
        self._pointer_style = style

    def _release_writing_cursor(self) -> None:
        """Stop the macOS text view from claiming the pointer over the whole window."""
        view = getattr(getattr(getattr(self.win, "backend", None), "winHandle", None), "_nsview", None)
        if view is None:
            return
        try:
            children = view.subviews()
            for index in range(int(children.count())):
                child = children.objectAtIndex_(index)
                if hasattr(child, "setSelectable_"):
                    child.setSelectable_(False)
                if hasattr(child, "setEditable_"):
                    child.setEditable_(False)
        except Exception:
            self._logger.debug("Could not change the system text cursor.", exc_info=True)

    def _apply_pointer_style(self, style: str) -> None:
        backend = getattr(self.win, "backend", None)
        if style in ("ibeam", "hand") and backend is not None and hasattr(backend, "setMouseCursor"):
            backend.setMouseCursor(style)
            return
        try:
            from pyglet.libs.darwin.cocoapy import ObjCClass

            ObjCClass("NSCursor").arrowCursor().set()
        except Exception:
            if backend is not None and hasattr(backend, "setMouseCursor"):
                backend.setMouseCursor("default")

    def _pointer_over(self, stim: Any, pos: Any) -> bool:
        try:
            return bool(stim.contains(float(pos[0]), float(pos[1])))
        except Exception:
            return False

    def attach_behavior(self, log: InteractionLog, marker_sink: Optional[Any] = None) -> None:
        """Start writing mouse and keyboard events. ``marker_sink`` receives LSL text."""
        self._behavior = log
        self._geom = {}
        self._marker_sink = marker_sink
        self._remember_display()

    def set_behavior_context(self, phase: str, task_id: str = "") -> None:
        self._bx_phase = phase
        self._bx_task = task_id

    def begin_tour(self) -> None:
        """Show the real layout and walk through each part. Space advances."""
        self._tour_index = -1
        self._awaiting_consent = True
        self.show_wait_screen(_TOUR_INTRO)
        self.set_behavior_context("instruction", "")

    def _show_tour_example(self) -> None:
        self.prepare_task_screen(
            code_text=_TOUR_DEMO,
            stimulus_type="text",
            image_path=None,
            show_label=True,
            label_text="Написано человеком",
            button_text=self._config.BUTTON_TEXT,
        )
        self._mode = "tour"
        self.input_box.hasFocus = False

    def advance_tour(self) -> bool:
        """Move to the next instruction page. False means the tour is finished."""
        self._tour_index += 1
        if self._tour_index == 0:
            self._awaiting_consent = False
            self._logger.info("Participant consent confirmed by Space")
            self._emit_action(kind="consent_accepted", region="instruction", key="space", action="agree")
            self._show_tour_example()
        if self._tour_index >= len(_TOUR_PAGES):
            self._emit_action(kind="tour_finished", region="instruction", action="advance")
            return False
        self._apply_tour_page()
        self._emit_action(
            kind="tour_page",
            region=str(_TOUR_PAGES[self._tour_index][0] or "overview"),
            action="advance",
            text=str(self._tour_index),
        )
        return True

    def _apply_tour_page(self) -> None:
        target, text = _TOUR_PAGES[self._tour_index]
        if target == "fixation" or self._tour_index == len(_TOUR_PAGES) - 1:
            self.show_wait_screen(text, fixation_demo=target == "fixation")
            return
        self._tour_caption.text = text
        self._tour_caption.color = _TOUR_CAPTION_RED if target else (0.9, 0.9, 0.9)
        self._tour_caption_box.lineColor = "red" if target else (0.35, 0.35, 0.35)
        self._tour_target = target
        self._place_tour_overlay()

    def _draw_tour_overlay(self) -> None:
        if self._tour_target and self._tour_highlight is not None:
            self._tour_highlight.draw()
        if self._tour_caption_box is not None:
            self._tour_caption_box.draw()
        if self._tour_caption is not None:
            self._tour_caption.draw()

    def _place_tour_overlay(self) -> None:
        target = self._tour_target
        stim = self._tour_target_stim(target)
        frame_left, frame_width, _ = self._frame()
        frame_right = frame_left + frame_width
        caption_width = min(0.82, frame_width)
        x, y = 0, -0.26
        self._tour_caption.height = 0.024
        if stim is not None:
            if target == "prompt":
                w_px, h_px = stim.boundingBox
                pixels = self._text_pixel_height()
                width, height = w_px / pixels, h_px / pixels
                x, y = stim.pos[0] + width / 2, stim.pos[1]
            else:
                (x, y), width, height = self._stim_box(stim)
            self._tour_highlight.pos = (x, y)
            padding = 0 if target == "code" else 0.024
            self._tour_highlight.width = width + padding
            self._tour_highlight.height = height + padding
            if target in ("badge", "prompt", "answer", "next"):
                highlight_left = x - width / 2
                caption_width = min(caption_width, highlight_left - frame_left - 0.032)
                x = highlight_left - caption_width / 2 - 0.032
        if target == "code":
            caption_width = float(self.input_box.size[0])
            x, y = float(self.input_box.pos[0]), 0.28
        self._tour_caption.wrapWidth = max(0.08, caption_width - 0.06)
        self._tour_caption.setText()
        caption_height = self._tour_caption.boundingBox[1] / self._text_pixel_height() + 0.06
        x = max(frame_left + caption_width / 2, min(x, frame_right - caption_width / 2))
        y = max(-0.47 + caption_height / 2, min(y, 0.47 - caption_height / 2))
        self._tour_caption.pos = (x, y)
        self._tour_caption_box.pos = (x, y)
        self._tour_caption_box.width = caption_width
        self._tour_caption_box.height = caption_height

    def show_badge_intro(self, poll_gaze: Any) -> None:
        """Show the badge alone, then move it to the task's sidebar."""
        if not self._show_badge:
            return

        self.input_box.hasFocus = False
        previous_visibility = self.win.mouseVisible
        self.win.mouseVisible = False
        self._mode = "badge_intro"
        self.set_behavior_context("badge_intro", self._bx_task)
        clock = self._core.Clock()

        try:
            self.win.callOnFlip(clock.reset)
            self.win.callOnFlip(
                self._emit_action, kind="badge_start", region="badge",
                action="show", text=self.badge_stim.text,
            )
            while True:
                self._fit_drawable()
                self._apply_task_layout()
                elapsed = clock.getTime()
                progress = min(1.0, max(0.0, (elapsed - self._config.BADGE_INTRO_SEC)
                                        / self._config.BADGE_MOVE_SEC))
                weight = progress * progress * (3 - 2 * progress)
                target_width, target_height = self.badge_box.size
                target_x, target_y = self.badge_box.pos
                self.badge_box.size = (
                    self._aspect_ratio() * (1 - weight) + target_width * weight,
                    1 - weight + target_height * weight,
                )
                self.badge_box.pos = (target_x * weight, target_y * weight)
                self.badge_stim.pos = self.badge_box.pos
                self.badge_stim.wrapWidth = self.badge_box.size[0] - 0.02
                self.badge_stim.height = 0.078 * (1 - weight) + 0.026 * weight
                self.badge_box.draw()
                self.badge_stim.draw()
                self.win.flip()
                poll_gaze()
                if progress >= 1:
                    break
        finally:
            self.win.mouseVisible = previous_visibility
            self._mode = "task"
            self.set_behavior_context("task", self._bx_task)
            self._paint_task()
            self._arm_next_button()

    def show_inter_trial_interval(self, poll_gaze: Any) -> None:
        """Show the blank and fixation phases, timing each from its first flip."""
        self.input_box.hasFocus = False
        previous_visibility = self.win.mouseVisible
        self.win.mouseVisible = False
        try:
            for phase, duration in (("blank", self._config.INTER_TRIAL_BLANK_SEC),
                                    ("fixation", self._config.INTER_TRIAL_FIXATION_SEC)):
                self.set_behavior_context(phase, self._bx_task)
                self._mode = phase
                clock = self._core.Clock()
                self.win.callOnFlip(clock.reset)
                self.win.callOnFlip(self._emit_action, kind=f"{phase}_start", region=phase, action="show")
                while True:
                    self._fit_drawable()
                    if phase == "fixation":
                        for bar in self._fixation_cross:
                            bar.draw()
                    self.win.flip()
                    poll_gaze()
                    if clock.getTime() >= duration:
                        break
        finally:
            self.win.mouseVisible = previous_visibility
            self.clear_keyboard_buffer()

    def _tour_target_stim(self, target: str) -> Any:
        return {
            "code": self.code_panel,
            "badge": self.badge_box,
            "prompt": self.prompt_stim,
            "answer": self.input_box,
            "next": self.next_button,
        }.get(target)

    def _stim_box(self, stim: Any) -> Tuple[Tuple[float, float], float, float]:
        pos = (float(stim.pos[0]), float(stim.pos[1]))
        size = getattr(stim, "size", None)
        if size is not None:
            return pos, float(size[0]), float(size[1])
        width = getattr(stim, "width", None)
        height = getattr(stim, "height", None)
        if width is not None and height is not None:
            return pos, float(width), float(height)
        return pos, float(getattr(stim, "wrapWidth", 0.8)), 0.08

    def _sample_pointer(self) -> None:
        if self.win is None:
            return
        pointer = getattr(self.win, "_mouse", None)
        if pointer is None:
            pointer = self._event.Mouse(win=self.win)
            self.win._mouse = pointer
        pos = pointer.getPos()
        x_pos, y_pos = float(pos[0]), float(pos[1])
        region = self._region_at(x_pos, y_pos)
        pressed = [bool(item) for item in pointer.getPressed()]
        previous = self._mouse_buttons
        for index, name in enumerate(_MOUSE_BUTTONS):
            if pressed[index] and not previous[index]:
                self._emit_pointer("mouse_down", x_pos, y_pos, region, name, "click")
            elif previous[index] and not pressed[index]:
                self._emit_pointer("mouse_up", x_pos, y_pos, region, name, "release")
        self._mouse_buttons = pressed
        moved = self._mouse_pos is None or (
            abs(x_pos - self._mouse_pos[0]) >= 0.003 or abs(y_pos - self._mouse_pos[1]) >= 0.003
        )
        if moved:
            held = next((name for index, name in enumerate(_MOUSE_BUTTONS) if pressed[index]), "")
            self._emit_pointer("mouse_move", x_pos, y_pos, region, held, "drag" if held else "move")
            self._mouse_pos = (x_pos, y_pos)
        wheel = getattr(pointer, "getWheelRel", None)
        if wheel is None:
            return
        try:
            rel = wheel()
        except Exception:
            return
        if rel is None:
            return
        if isinstance(rel, (int, float)):
            dx, dy = 0.0, float(rel)
        else:
            dx, dy = float(rel[0]), float(rel[1])
        if dx or dy:
            self._emit_action(
                kind="mouse_wheel",
                region=region,
                action="scroll",
                text=f"{dx:.3f},{dy:.3f}",
                x_pos=x_pos,
                y_pos=y_pos,
            )
            if self._mode == "task" and region == "code" and dy:
                steps = max(1, round(abs(dy)))
                self._scroll_by(-steps if dy > 0 else steps)
            elif self._mode == "question" and self._dropdown_open and dy:
                steps = max(1, round(abs(dy)))
                self._scroll_dropdown(-steps if dy > 0 else steps)

    def _sample_releases(self) -> None:
        for key, entry in self._live_keys:
            duration = getattr(key, "duration", None)
            if duration is None or id(key) in self._released_ids:
                continue
            self._released_ids.add(id(key))
            if "duration" in entry:
                entry["duration"] = float(duration)
            self._emit_key("key_up", str(entry.get("key_name", getattr(key, "name", ""))))

    def _sample_text(self) -> None:
        if self.input_box is None or self._mode not in ("task", "tour"):
            return
        current = str(self.input_box.text)
        if current == self._last_answer:
            return
        previous = self._last_answer
        self._last_answer = current
        if self._mode == "task" and self.prompt_stim.text != self._config.PROMPT_TEXT:
            self.prompt_stim.text = self._config.PROMPT_TEXT
        self._emit_action(kind="text_change", region="answer", action="edit", text=current, extra=previous)

    def _emit_key(self, kind: str, name: str) -> None:
        x_pos, y_pos = self._mouse_pos or (None, None)
        region = "answer" if self._mode in ("task", "tour") else self._bx_phase
        if self._mouse_pos is not None:
            region = self._region_at(self._mouse_pos[0], self._mouse_pos[1])
        self._emit_action(
            kind=kind,
            region=region,
            key=name,
            action=key_action(name),
            x_pos=x_pos,
            y_pos=y_pos,
        )

    def _emit_pointer(
        self,
        kind: str,
        x_pos: float,
        y_pos: float,
        region: str,
        button: str,
        action: str,
    ) -> None:
        self._emit_action(
            kind=kind,
            region=region,
            button=button,
            action=action,
            x_pos=x_pos,
            y_pos=y_pos,
        )

    def _emit_action(
        self,
        kind: str,
        region: str = "",
        button: str = "",
        key: str = "",
        action: str = "",
        text: str = "",
        extra: str = "",
        x_pos: Optional[float] = None,
        y_pos: Optional[float] = None,
    ) -> None:
        if self._behavior is None or self._awaiting_consent:
            return
        placed: Dict[str, Any] = {}
        if x_pos is not None and y_pos is not None:
            placed = map_pointer(x_pos, y_pos, self._remember_display())
        trial_t = None
        clock = getattr(self.keyboard, "clock", None)
        if clock is not None:
            trial_t = float(clock.getTime())
        event = {
            "t_mono": float(self._core.getTime()) if self._core is not None else None,
            "t_trial": trial_t,
            "phase": self._bx_phase,
            "task_id": self._bx_task,
            "kind": kind,
            "x": x_pos,
            "y": y_pos,
            "x_px": placed.get("x_px"),
            "y_px": placed.get("y_px"),
            "x_pt": placed.get("x_pt"),
            "y_pt": placed.get("y_pt"),
            "x_screen": placed.get("x_screen"),
            "y_screen": placed.get("y_screen"),
            "scale": placed.get("scale"),
            "win_w": placed.get("win_w"),
            "win_h": placed.get("win_h"),
            "screen_w": placed.get("screen_w"),
            "screen_h": placed.get("screen_h"),
            "button": button,
            "region": region,
            "key": key,
            "action": action,
            "text": text,
            "extra": extra,
        }
        self._behavior.write(event)
        marker = marker_for(event)
        if marker and self._marker_sink is not None:
            self._marker_sink(marker)

    def _remember_display(self) -> Dict[str, Any]:
        """Refresh machine.json when the window size or screen changes."""
        if self.win is None:
            return self._geom
        now = time.monotonic()
        if self._geom and now < self._next_display_check:
            return self._geom
        self._next_display_check = now + 0.25
        geometry = window_geometry(self.win)
        if geometry == self._geom:
            return self._geom
        self._geom = geometry
        if self._behavior is not None:
            info = collect()
            info["window"] = self._geom
            self._behavior.note_machine(info)
        return self._geom

    def _region_at(self, x_pos: float, y_pos: float) -> str:
        point = (x_pos, y_pos)
        if self._mode == "wait":
            if self.code_stim is not None and self._pointer_over(self.code_stim, point):
                return "instruction"
            return "background"
        if self._mode == "badge_intro":
            return "badge" if self._pointer_over(self.badge_box, point) else "background"
        if self._mode == "question":
            for index in range(self._visible_option_count):
                if self._pointer_over(self._option_boxes[index], point):
                    return f"option_{self._dropdown_offset + index + 1}"
            if self._question_dropdown:
                if self._pointer_over(self.next_button, point):
                    return "dropdown"
                if self._dropdown_open:
                    for region, box in zip(("dropdown_up", "dropdown_down"), self._option_boxes[-2:]):
                        if self._pointer_over(box, point):
                            return region
            if self._question_has_text:
                if self._pointer_over(self.input_box, point):
                    return "answer"
                if self._pointer_over(self.next_button, point):
                    return "next"
            if self.code_stim is not None and self._pointer_over(self.code_stim, point):
                return "question"
            return "background"
        if (
            self._mode == "tour"
            and self._tour_caption_box is not None
            and self._pointer_over(self._tour_caption_box, point)
        ):
            return "instruction"
        ordered = (
            ("next", self.next_button),
            ("answer", self.input_box),
            ("prompt", self.prompt_stim),
            ("badge", self.badge_box if self._show_badge else None),
            ("progress", self.progress_stim),
            ("code", self.code_panel),
        )
        for name, stim in ordered:
            if stim is not None and self._pointer_over(stim, point):
                return name
        return "background"

    def begin_question(
        self,
        prompt: str,
        options: List[str],
        index: int,
        total: int,
        *,
        allow_text: bool = False,
        dropdown: bool = False,
        scale: bool = False,
    ) -> None:
        """Show a questionnaire item with choices, a text box, or both."""
        self.clear_keyboard_buffer()
        self._mode = "question"
        self._question_options = [str(option) for option in options]
        self._question_has_text = allow_text
        self._question_scale = scale
        self._question_dropdown = dropdown
        self._dropdown_open = False
        self._dropdown_offset = 0
        self._pending_choice = None
        self._show_image = False
        self._show_badge = False
        self._ensure_option_stims()
        self.code_stim.color = self._config.CODE_COLOR
        self.code_stim.text = prompt
        self.progress_stim.text = f"Вопрос {index} из {total}"
        self._layout_question()
        self.input_box.hasFocus = allow_text
        if allow_text:
            self.input_box.placeholder = "Ваш вариант ответа" if options else "Введите ответ"
            self.input_box.clear()
            self.button_label.text = "Отправить ответ"
            self._arm_next_button()

    def _layout_question(self) -> None:
        self.code_stim.anchorHoriz = "center"
        self.code_stim.anchorVert = "center"
        self.code_stim.alignText = "center"
        self.code_stim.pos = (0, 0.34)
        self.code_stim.wrapWidth = self._aspect_ratio() * 0.7
        self.code_stim.height = self._config.PROMPT_LETTER_HEIGHT
        self.progress_stim.height = 0.028
        self.progress_stim.pos = (-self._aspect_ratio() / 2.0 + self._config.MARGIN, 0.455)
        top = 0.24 if self._question_has_text else 0.18
        spacing = 0.072 if self._question_has_text else 0.09
        width = min(1.2, self._frame()[1])
        if self._question_dropdown:
            width = min(0.52, width)
            top, spacing = 0.12, 0.068
            self.next_button.size = (width, 0.066)
            self.next_button.pos = (0, 0.20)
            self.button_label.pos = self.next_button.pos
            self.button_label.height = 0.024
            self.button_label.wrapWidth = width - 0.03
            prompt = ("Выберите число" if all(value.isdecimal() for value in self._question_options)
                      else "Выберите вариант")
            arrow = "▴" if self._dropdown_open else "▾"
            self.button_label.text = f"{prompt}  {arrow}"
        if self._question_dropdown and not self._dropdown_open:
            visible = []
        else:
            visible = self._question_options[self._dropdown_offset:self._dropdown_offset + _QUESTION_PAGE_SIZE]
        self._visible_option_count = len(visible)
        for option_index, text in enumerate(visible):
            y_pos = top - option_index * spacing
            box = self._option_boxes[option_index]
            label = self._option_labels[option_index]
            box.pos = (0, y_pos)
            box.width = width
            box.height = 0.060 if self._question_has_text or self._question_dropdown else 0.075
            label.height = 0.026
            label.wrapWidth = box.width - 0.06
            label.pos = (0, y_pos)
            plain_label = self._question_has_text or self._question_dropdown or self._question_scale
            label.text = text if plain_label else f"{option_index + 1}.  {text}"
        if self._dropdown_open:
            for index, text in enumerate(("Предыдущие", "Следующие"), start=_QUESTION_PAGE_SIZE):
                box = self._option_boxes[index]
                label = self._option_labels[index]
                box.pos = ((index - _QUESTION_PAGE_SIZE - 0.5) * width / 2, -0.37)
                box.width = width / 2 - 0.012
                box.height = 0.064
                label.pos = box.pos
                label.wrapWidth = box.width - 0.012
                label.height = 0.019
                disabled = self._dropdown_offset == 0 if index == _QUESTION_PAGE_SIZE else (
                    self._dropdown_offset + _QUESTION_PAGE_SIZE >= len(self._question_options)
                )
                label.color = (0.25, 0.25, 0.25) if disabled else (0.9, 0.9, 0.9)
                label.text = text
        if self._question_has_text:
            width = min(1.2, self._frame()[1])
            self.input_box.letterHeight = 0.028
            self.input_box.size = (width, 0.13)
            answer_y = 0.10
            if self._question_options:
                last_option_y = top - (len(self._question_options) - 1) * spacing
                answer_y = last_option_y - 0.125
            self.input_box.pos = (0, answer_y)
            button_width = min(0.44, width)
            self.next_button.size = (button_width, 0.075)
            self.next_button.pos = (0, answer_y - 0.145)
            self.button_label.height = 0.024
            self.button_label.wrapWidth = button_width - 0.03
            self.button_label.pos = self.next_button.pos
        self._laid_out_size = self._current_size()

    def draw_question(self) -> None:
        self._fit_drawable()
        if self._current_size() != self._laid_out_size:
            self._layout_question()
        self.progress_stim.draw()
        self.code_stim.draw()
        for index in range(self._visible_option_count):
            self._option_boxes[index].draw()
            self._option_labels[index].draw()
        if self._dropdown_open:
            for index in range(_QUESTION_PAGE_SIZE, _QUESTION_PAGE_SIZE + 2):
                self._option_boxes[index].draw()
                self._option_labels[index].draw()
        if self._question_has_text:
            self.input_box.hasFocus = True
            self.input_box.draw()
        if self._question_has_text or self._question_dropdown:
            self.next_button.draw()
            self.button_label.draw()
        self._sync_pointer()
        self._flip()

    def take_question_choice(self, pressed: List[Dict[str, Any]]) -> Optional[int]:
        clicked = self._pending_choice
        self._pending_choice = None
        for item in ([] if self._question_has_text or self._question_dropdown else pressed):
            name = str(item.get("key_name", ""))
            if len(name) == 1 and name.isdigit():
                choice = int(name) - 1
                if 0 <= choice < len(self._question_options):
                    self._note_choice(choice)
                    return choice
        if clicked is not None and 0 <= clicked < len(self._question_options):
            self._note_choice(clicked)
            return clicked
        return None

    def _scroll_dropdown(self, step: int) -> None:
        last_offset = max(0, len(self._question_options) - _QUESTION_PAGE_SIZE)
        offset = min(last_offset, max(0, self._dropdown_offset + step))
        if offset != self._dropdown_offset:
            self._dropdown_offset = offset
            self._layout_question()

    def take_question_text(self) -> Optional[str]:
        if not self._question_has_text or not self.check_next_clicked():
            return None
        answer = self.get_user_input().strip()
        if not answer:
            return None
        self._emit_action(kind="question_text", region="answer", action="answer", text=answer)
        return answer

    def _note_choice(self, choice: int) -> None:
        self._emit_action(
            kind="question_choice",
            region=f"option_{choice + 1}",
            action="answer",
            key=str(choice + 1),
            text=self._question_options[choice],
        )

    def _ensure_option_stims(self) -> None:
        if self.win is None or self._option_boxes:
            return
        visual = self._visual
        config = self._config
        for _ in range(_QUESTION_PAGE_SIZE + 2):
            self._option_boxes.append(
                visual.Rect(
                    self.win,
                    width=1.2,
                    height=0.075,
                    units=config.UNITS,
                    fillColor=(-0.55, -0.55, -0.55),
                    lineColor=(0.45, 0.45, 0.45),
                    lineWidth=2,
                    autoLog=False,
                )
            )
            self._option_labels.append(
                visual.TextStim(
                    self.win,
                    text="",
                    font=config.FONT_UI,
                    color=(0.9, 0.9, 0.9),
                    height=0.026,
                    units=config.UNITS,
                    anchorHoriz="center",
                    anchorVert="center",
                    alignText="center",
                    wrapWidth=1.1,
                    autoLog=False,
                )
            )

    def get_user_input(self) -> str:
        """Return the answer box contents exactly as typed."""
        return str(self.input_box.text)

    def _install_next_handler(self) -> None:
        from pyglet.window import mouse

        handle = self.win.backend.winHandle

        def on_mouse_press(x: float, y: float, button: int, modifiers: int) -> None:
            if button != mouse.LEFT:
                return
            if self._mode not in ("task", "form", "question"):
                return
            width, height = handle.get_size()
            if height <= 0:
                return
            point = ((x - width / 2) / height, y / height - 0.5)
            if self._mode == "question":
                region = self._region_at(*point)
                if region.startswith("option_"):
                    self._pending_choice = int(region.split("_", 1)[1]) - 1
                elif region == "dropdown":
                    self._dropdown_open = not self._dropdown_open
                    self._layout_question()
                elif region == "dropdown_up":
                    self._scroll_dropdown(-_QUESTION_PAGE_SIZE)
                elif region == "dropdown_down":
                    self._scroll_dropdown(_QUESTION_PAGE_SIZE)
                elif self._question_has_text and region == "next" and self._next_press is None:
                    self._queue_next_press(*point)
            elif self._next_press is None:
                self._queue_next_press(*point)

        handle.push_handlers(on_mouse_press=on_mouse_press)

    def _queue_next_press(self, x: float, y: float) -> None:
        (cx, cy), width, height = self._stim_box(self.next_button)
        if abs(x - cx) <= width / 2 and abs(y - cy) <= height / 2:
            self._next_press = (x, y)

    def check_next_clicked(self) -> bool:
        """Consume a native press even if the mouse was released between frames."""
        if self._next_press is None:
            return False
        x, y = self._next_press
        self._next_press = None
        if self._mode == "task" and self._task is not None:
            try:
                parse_reported_lines(
                    self.get_user_input(),
                    max_line=len(source_lines(str(self._task["code_text"]))),
                )
            except ValueError as exc:
                self.prompt_stim.text = str(exc)
                self._emit_action(kind="next_rejected", region="next", action="invalid_answer")
                return False
        self._emit_action(kind="next_accepted", region="next", button="left", action="advance",
                          x_pos=x, y_pos=y)
        return True

    def sync_keyboard_clock(self, clock: Any) -> None:
        """Time keystroke reaction times from the trial clock."""
        self.keyboard.clock = clock

    def clear_keyboard_buffer(self) -> None:
        """Drop keys that arrived before the trial and reset the stroke log."""
        self.keyboard.clearEvents()
        self._event.clearEvents()
        self._sample_releases()
        self._live_keys = [
            (key, entry)
            for key, entry in self._live_keys
            if id(key) not in self._released_ids
        ]
        self._keystroke_log = []

    def read_key_names(self) -> List[str]:
        """Read hardware-keyboard names and keep them in the behavior log."""
        names: List[str] = []
        for key in self.keyboard.getKeys(waitRelease=False):
            name = str(key.name)
            names.append(name)
            self._emit_key("key_down", name)
            self._live_keys.append((key, {"key_name": name}))
        return names

    def poll_keystrokes(self) -> List[Dict[str, Any]]:
        """Append new presses to the trial log and return just those presses.

        Duration is filled later, because PsychoPy only knows it after the
        key is released; the same ``KeyPress`` object is kept so the value
        can be copied at the end of the trial.
        """
        fresh: List[Dict[str, Any]] = []
        for key in self.keyboard.getKeys(waitRelease=False):
            name = str(key.name)
            rt_value = getattr(key, "rt", None)
            if rt_value is None and getattr(self.keyboard, "clock", None) is not None:
                rt_value = self.keyboard.clock.getTime()
            duration_value = getattr(key, "duration", None)
            entry: Dict[str, Any] = {
                "key_name": name,
                "rt": None if rt_value is None else float(rt_value),
                "duration": None if duration_value is None else float(duration_value),
            }
            self._keystroke_log.append(entry)
            self._live_keys.append((key, entry))
            fresh.append(entry)
            self._emit_key("key_down", name)
            if self._mode == "task" and self._code_layout == "scroll" and name in ("pageup", "pagedown"):
                step = max(1, self._capacity - 1)
                self._scroll_by(step if name == "pagedown" else -step, page=True)
        return fresh

    def collect_keystroke_log(self) -> List[Dict[str, Any]]:
        """Return a copy of the stroke log with release durations filled in."""
        for key, entry in self._live_keys:
            duration_value = getattr(key, "duration", None)
            if duration_value is not None:
                entry["duration"] = float(duration_value)
        return [dict(item) for item in self._keystroke_log]

    def close(self) -> None:
        """Close the window. A second call is a no-op."""
        if self._closed:
            return
        self._closed = True
        win = self.win
        self.win = None
        if win is None:
            return
        try:
            win.close()
            self._logger.info("PsychoPy window closed.")
        except Exception:
            self._logger.exception("Error while closing the PsychoPy window.")
        if self._behavior is not None:
            self._behavior.close()
            self._behavior = None

    def _try_show_image(self, image_path: Optional[Path]) -> bool:
        if image_path is None or not image_path.is_file():
            self._logger.error(
                "Image stimulus is missing (%s). Showing numbered text instead.",
                image_path,
            )
            return False
        try:
            pixel_width, pixel_height = image_pixel_size(image_path)
            box_width, box_height, _ = self._code_viewport()
            scale = (box_width - 0.04) / pixel_width
            if self._code_layout == "fit":
                scale = min(scale, (box_height - 2 * _CODE_VERTICAL_PADDING) / pixel_height)
            if image_path.parent == self._config.resolve_path("assets/stimuli"):
                scale = min(scale, self._config.CODE_LETTER_HEIGHT / _RENDERED_CODE_FONT_PX)
                self.code_image.image = self._builtin_code_image(image_path)
            else:
                self.code_image.image = str(image_path)
            self.code_image.size = (pixel_width * scale, pixel_height * scale)
            self._position_code_image()
        except Exception:
            self._logger.exception(
                "Could not load %s. Showing numbered text instead.",
                image_path,
            )
            return False
        self._logger.info("Showing image %s", image_path.name)
        return True

    @staticmethod
    def _builtin_code_image(path: Path) -> Any:
        """Composite the grayscale stimulus lettering onto the live panel color."""
        from PIL import Image

        with Image.open(path) as source:
            gray = source.convert("L")
        background = gray.getpixel((0, 0))
        coverage = [max(0, round((shade - background) * 255 / max(1, 255 - background)))
                    for shade in range(256)]
        lettering = Image.new("RGBA", gray.size, "white")
        lettering.putalpha(gray.point(coverage))
        return lettering

    def _paint_task(self) -> None:
        """Lay out the snippet, the source badge, and the answer bar."""
        task = self._task
        if task is None:
            return
        self._apply_task_layout()
        self.prompt_stim.text = self._config.PROMPT_TEXT
        self.next_button.text = ""
        if self.button_label is not None:
            self.button_label.text = str(task["button_text"])
        self._show_badge = bool(task["show_label"] and str(task["label_text"]).strip())
        self.badge_stim.text = str(task["label_text"])
        self._show_image = False
        self._compact_code = False
        self._run_count = 0
        self._guide_count = 0
        image_path = task["image_path"]
        if self._line_style != "rainbow" and task["stimulus_type"] == "image":
            self._show_image = self._try_show_image(image_path)
        if self._show_image:
            self._view_changed = False
        else:
            self._show_numbered_text(str(task["code_text"]))
        self._laid_out_size = self._current_size()

    def _show_numbered_text(self, code_text: str) -> None:
        lines = format_numbered_code(code_text.expandtabs(4)).split("\n")
        width, height, _center = self._code_viewport()
        usable = max(0.01, width - 0.08)
        content_height = height - 2 * _CODE_VERTICAL_PADDING
        natural = self._config.CODE_LETTER_HEIGHT
        anchor = self._rows[self._scroll] if self._rows and self._code_layout == "scroll" else None
        if self._code_layout == "fit":
            letter, advance, wrapped = self._fit_code_rows(lines, usable, content_height)
            capacity = len(wrapped)
        else:
            letter = natural
            advance = self._cell_width(letter)
            wrapped = wrap_code(lines, int(usable / advance))
            capacity = max(1, int((content_height) / (letter * 1.32)))
        self._letter = letter
        self._advance = advance
        self._rows = wrapped
        self._capacity = capacity
        self._scroll = 0
        if anchor is not None:
            for index, row in enumerate(wrapped):
                if (row.line, row.start) >= (anchor.line, anchor.start):
                    self._scroll = index
                    break
        self._scroll = clamp_scroll(self._scroll, len(wrapped), capacity)
        if self._line_style == "rainbow":
            self._painted_lines, self._bracket_guides = bracket_paint(lines)
        else:
            self._painted_lines = [[(line, self._config.CODE_COLOR)] for line in lines]
            self._bracket_guides = []
        if self._compact_code:
            letter = self._render_compact_code(usable, content_height)
        else:
            self._render_code_page()
        self._logger.info(
            "Code layout lines=%d rows=%d visible=%d letter_px=%.1f mode=%s",
            len(lines),
            len(wrapped),
            min(capacity, len(wrapped)),
            letter * self._current_size()[1],
            self._code_layout,
        )

    def _fit_code_rows(
        self, lines: List[str], width: float, height: float
    ) -> Tuple[float, float, List[CodeRow]]:
        """Choose the largest font that fits the wrapped code in the viewport."""
        pixels = max(1, self._text_pixel_height())
        minimum = 7
        low, high = minimum, max(minimum, int(self._config.CODE_LETTER_HEIGHT * pixels))
        while low <= high:
            size = (low + high) // 2
            # Keep float conversion away from TextStim's integer rounding boundary.
            letter = (size + 0.01) / pixels
            advance = self._cell_width(letter)
            rows = wrap_code(lines, int(width / advance))
            if len(rows) * letter * 1.32 <= height:
                low = size + 1
            else:
                high = size - 1
        self._compact_code = high < minimum
        letter = (max(minimum, high) + 0.01) / pixels
        advance = self._cell_width(letter)
        columns = int(width / advance)
        if self._compact_code:
            # At tiny sizes native glyphs can vanish. Balance the width and
            # height of the text before rendering and downsampling it.
            columns = max(columns, round(len(lines) * width / height * 2))
        return letter, advance, wrap_code(lines, columns)

    def _render_compact_code(self, width: float, height: float) -> float:
        from PIL import Image, ImageDraw, ImageFont
        from matplotlib.font_manager import FontProperties, findfont
        from psychopy.colors import Color

        font_path = findfont(FontProperties(family=[self._config.FONT_CODE, "monospace"]))
        font = ImageFont.truetype(font_path, 14)
        cell = font.getlength("M")
        step = sum(font.getmetrics())
        rows = self._rows
        columns = max(row.indent + row.end - row.start for row in rows)
        background = tuple(map(round, Color(self.code_panel.fillColor, self.code_panel.colorSpace).rgb255))
        canvas = Image.new("RGB", (int((columns + 1) * cell + 1), len(rows) * step), background)
        draw = ImageDraw.Draw(canvas)
        palette = {}
        for index, row in enumerate(rows):
            for column, text, color in self._row_runs(row):
                if color not in palette:
                    palette[color] = tuple(map(int, Color(color, "rgb").rgb255))
                draw.text((column * cell, index * step), text, font=font, fill=palette[color])

        fitted_width, fitted_height = fit_within(*canvas.size, width, height)
        pixels = self._current_size()[1]
        self.code_image.image = canvas.resize(
            (max(1, round(fitted_width * pixels)), max(1, round(fitted_height * pixels))),
            Image.Resampling.LANCZOS,
        )
        self.code_image.size = (fitted_width, fitted_height)
        x, y = self.code_panel.pos
        self.code_image.pos = (
            x - self.code_panel.width / 2 + 0.04 + fitted_width / 2,
            y + self.code_panel.height / 2 - _CODE_VERTICAL_PADDING - fitted_height / 2,
        )
        self._visible_rows = rows
        self._view_changed = True
        return fitted_height / len(rows) / 1.32

    def _cell_width(self, letter: float) -> float:
        self.code_stim.wrapWidth = 8.0
        self.code_stim.height = letter
        self.code_stim.text = "MMMM"
        pixel_height = self._text_pixel_height() or 1
        return self.code_stim.boundingBox[0] / (4 * pixel_height)

    def _position_code_image(self) -> None:
        width, height, (x, y) = self._code_viewport()
        image_width, image_height = self.code_image.size
        overflow = max(0.0, image_height - height + 2 * _CODE_VERTICAL_PADDING)
        self._image_offset = max(0.0, min(self._image_offset, overflow))
        self.code_image.pos = (
            x - width / 2 + 0.015 + image_width / 2,
            y + height / 2 - _CODE_VERTICAL_PADDING - image_height / 2 + self._image_offset,
        )

    def _draw_code_image(self) -> None:
        if self._code_layout == "fit":
            self.code_image.draw()
            return
        width, height, (x, y) = self._code_viewport()
        pixels_w, pixels_h = self._current_size()
        left = round(pixels_w / 2 + (x - width / 2) * pixels_h)
        bottom = round((0.5 + y - height / 2) * pixels_h)
        previous = self.win.scissor
        self.win.scissor = (left, bottom, round(width * pixels_h), round(height * pixels_h))
        try:
            self.code_image.draw()
        finally:
            self.win.scissor = previous

    def _scroll_by(self, delta: int, *, page: bool = False) -> None:
        if self._code_layout != "scroll" or not delta:
            return
        if self._show_image:
            if page:
                self._image_offset += self.code_panel.height * (0.9 if delta > 0 else -0.9)
            else:
                self._image_offset += delta * self._config.CODE_LETTER_HEIGHT * 3
            self._position_code_image()
            return
        nxt = clamp_scroll(self._scroll + delta, len(self._rows), self._capacity)
        if nxt != self._scroll:
            self._scroll = nxt
            self._render_code_page()

    def _row_runs(self, row: CodeRow):
        offset = 0
        for text, color in self._painted_lines[row.line]:
            start = max(row.start, offset)
            end = min(row.end, offset + len(text))
            if end > start:
                yield row.indent + start - row.start, text[start - offset:end - offset], color
            offset += len(text)
            if offset >= row.end:
                break

    def _render_code_page(self) -> None:
        page = self._rows[self._scroll:self._scroll + self._capacity]
        self._visible_rows = page
        self._view_changed = bool(page)
        if not page:
            self._run_count = 0
            self._guide_count = 0
            return
        center_x, center_y = self.code_panel.pos
        left = center_x - self.code_panel.width / 2 + 0.04
        top = center_y + self.code_panel.height / 2 - _CODE_VERTICAL_PADDING
        step = self._letter * 1.32
        self._run_count = 0
        for visual_row, row in enumerate(page):
            for column, text, color in self._row_runs(row):
                self._ensure_run_stims(self._run_count + 1)
                stim = self.run_stims[self._run_count]
                stim.height = self._letter
                stim.wrapWidth = max(8.0, (len(text) + 2) * self._advance)
                stim.text = text
                stim.color = color
                stim.pos = (left + column * self._advance, top - visual_row * step)
                self._run_count += 1
        self._guide_count = 0
        for opening, closing, indent, color in self._bracket_guides:
            if opening > page[-1].line or closing < page[0].line:
                continue
            # A vertical guide applies only while both ends share the original grid.
            visible = [i for i, row in enumerate(page) if opening <= row.line <= closing]
            if not visible or any(page[i].start for i in visible):
                continue
            first, last = visible[0], visible[-1]
            self._ensure_guide_stims(self._guide_count + 1)
            guide = self.guide_stims[self._guide_count]
            x = left + (indent + 0.45) * self._advance
            guide.start = (x, top - first * step - (self._letter if page[first].line == opening else 0))
            guide.end = (x, top - last * step - (self._letter if page[last].line < closing else 0))
            guide.lineColor = color
            self._guide_count += 1

    def _ensure_guide_stims(self, count: int) -> None:
        if self.win is None:
            return
        visual = self._visual
        while len(self.guide_stims) < count:
            self.guide_stims.append(
                visual.Line(
                    self.win,
                    start=(0, 0),
                    end=(0, -0.1),
                    units=self._config.UNITS,
                    lineColor=(1, 1, 1),
                    lineWidth=2,
                    autoLog=False,
                )
            )

    def _ensure_run_stims(self, needed: int) -> None:
        if self.win is None:
            return
        visual = self._visual
        config = self._config
        while len(self.run_stims) < needed:
            self.run_stims.append(
                visual.TextStim(
                    self.win,
                    text="",
                    font=config.FONT_CODE,
                    color=config.CODE_COLOR,
                    height=config.CODE_LETTER_HEIGHT,
                    units=config.UNITS,
                    anchorHoriz="left",
                    anchorVert="top",
                    alignText="left",
                    wrapWidth=8.0,
                    autoLog=False,
                )
            )

    def _set_resizable(self, enabled: bool) -> None:
        """Let the participant drag the window edges.

        Changing the macOS style mask on a fullscreen window grabs the display
        and leaves a black screen that no longer answers the keyboard.
        """
        if self.win is None or bool(getattr(self.win, "fullscr", False)):
            return
        handle = getattr(getattr(self.win, "backend", None), "winHandle", None)
        if handle is None:
            return
        handle._resizable = bool(enabled)
        nswindow = getattr(handle, "_nswindow", None)
        if nswindow is None:
            return
        try:
            from pyglet.libs.darwin.cocoapy.cocoalibs import NSResizableWindowMask
        except Exception:
            return
        mask = int(nswindow.styleMask())
        if enabled:
            mask |= NSResizableWindowMask
        else:
            mask &= ~int(NSResizableWindowMask)
        nswindow.setStyleMask_(mask)

    def _current_size(self) -> Tuple[int, int]:
        if self.win is None:
            return self._config.WINDOW_SIZE
        size = self.win.size
        return int(size[0]), int(size[1])

    def _text_pixel_height(self) -> int:
        # TextStim.boundingBox uses logical pixels on PsychoPy's Retina backend.
        return int(self.win.clientSize[1]) if self.win.useRetina else self._current_size()[1]

    def _fit_drawable(self) -> None:
        """Apply operator commands and keep the viewport aligned with the native window."""
        win = self.win
        if win is None:
            return
        while True:
            try:
                requested = self._display_requests.get_nowait()
            except Empty:
                break
            if requested == "stop":
                raise OperatorStopped("Session stopped by the operator.")
            try:
                if requested in ("fullscreen", "windowed"):
                    self.set_fullscreen(requested == "fullscreen")
                elif requested in ("code-fit", "code-scroll"):
                    self.set_code_layout("scroll" if requested == "code-scroll" else "fit")
            except Exception:
                self._logger.exception("Could not apply the operator command %s", requested)
        backend = win.backend
        handle = backend.winHandle
        points = handle.get_size()
        pixels = handle.get_framebuffer_size()
        if min(*points, *pixels) < 2:
            return
        if tuple(win.clientSize) != points or self._current_size() != pixels:
            win.clientSize[:] = points
            backend._frameBufferSize[:] = pixels
            win.resetViewport()
            win.resetEyeTransform()
            self._laid_out_size = None
            self._next_display_check = 0.0
        if self._behavior is not None:
            self._remember_display()

    def _apply_task_layout(self) -> None:
        _, usable_width, _ = self._frame()
        box_width, box_height, center = self._code_viewport()
        self.code_panel.width = box_width
        self.code_panel.height = box_height
        self.code_panel.pos = center

        self.code_stim.anchorHoriz = "left"
        self.code_stim.anchorVert = "top"
        self.code_stim.alignText = "left"
        left = center[0] - box_width / 2
        self.code_stim.pos = (left + 0.04, center[1] + box_height / 2 - _CODE_VERTICAL_PADDING)
        self.code_stim.wrapWidth = box_width - 0.08
        self.code_stim.height = self._config.CODE_LETTER_HEIGHT

        self.progress_stim.height = 0.024
        self.badge_stim.height = 0.026
        sidebar_left = left + box_width + _CODE_SIDEBAR_GAP
        sidebar_width = usable_width + self._config.MARGIN - _CODE_OUTER_GAP - box_width - _CODE_SIDEBAR_GAP
        sidebar_x = sidebar_left + sidebar_width / 2
        self.badge_stim.wrapWidth = sidebar_width - 0.02
        self.badge_box.size = (sidebar_width, 0.06)
        self.progress_stim.pos = (left, 0.474)
        self.badge_box.pos = (sidebar_x, 0.455)
        self.badge_stim.pos = self.badge_box.pos

        self.prompt_stim.anchorHoriz = "left"
        self.prompt_stim.anchorVert = "center"
        self.prompt_stim.alignText = "left"
        self.prompt_stim.pos = (sidebar_left, 0.08)
        self.prompt_stim.wrapWidth = sidebar_width
        self.prompt_stim.height = self._config.PROMPT_LETTER_HEIGHT
        self.input_box.letterHeight = self._config.CODE_LETTER_HEIGHT
        self.input_box.size = (sidebar_width, 0.09)
        self.input_box.pos = (sidebar_x, -0.065)
        self.next_button.size = (sidebar_width, 0.09)
        self.next_button.pos = (sidebar_x, -0.20)
        self.button_label.pos = self.next_button.pos
        self.button_label.height = 0.024
        self.button_label.wrapWidth = sidebar_width - 0.03

    def _apply_form_layout(self) -> None:
        left, usable_width, _top = self._frame()
        aspect = self._aspect_ratio()
        self.code_stim.anchorHoriz = "center"
        self.code_stim.anchorVert = "center"
        self.code_stim.alignText = "center"
        self.code_stim.pos = (0, 0.12)
        self.code_stim.wrapWidth = aspect * 0.7
        self.code_stim.height = self._config.PROMPT_LETTER_HEIGHT
        self._place_answer_bar(left, usable_width)

    def _place_answer_bar(self, left: float, usable_width: float) -> None:
        button_width = min(0.56, usable_width * 0.43)
        gap = 0.03
        input_width = usable_width - button_width - gap
        y_pos = -0.42
        self.input_box.letterHeight = self._config.CODE_LETTER_HEIGHT
        self.input_box.pos = (left + input_width / 2.0, y_pos)
        self.input_box.size = (input_width, 0.11)
        self.next_button.pos = (left + input_width + gap + button_width / 2.0, y_pos)
        self.next_button.size = (button_width, 0.11)
        if self.button_label is not None:
            self.button_label.height = 0.024
            self.button_label.wrapWidth = button_width - 0.03
            self.button_label.pos = self.next_button.pos

    def _code_viewport(self) -> Tuple[float, float, Tuple[float, float]]:
        """Fixed rectangle for the code display."""
        left, usable_width, _ = self._frame()
        left_margin_gain = self._config.MARGIN - _CODE_OUTER_GAP
        left -= left_margin_gain
        box_top = 0.448
        box_bottom = -0.493
        box_height = box_top - box_bottom
        sidebar_width = min(0.37, usable_width * 0.34)
        code_width = usable_width + left_margin_gain - sidebar_width - _CODE_SIDEBAR_GAP
        center = (left + code_width / 2, (box_top + box_bottom) / 2)
        return code_width, box_height, center

    def _frame(self) -> Tuple[float, float, float]:
        aspect = self._aspect_ratio()
        half_width = aspect / 2.0
        margin = self._config.MARGIN
        left = -half_width + margin
        usable_width = aspect - (2.0 * margin)
        top = 0.5 - margin
        return left, usable_width, top

    def _write_placeholder(self) -> Path:
        path = self._config.resolve_path(self._config.DATA_OUT_DIR) / "_placeholder.png"
        # PsychoPy rgb -0.8 is about 26/255, the same gray as the window.
        write_solid_png(path, 8, 8, (26, 26, 26))
        return path

    def _arm_next_button(self) -> None:
        """Discard any click received before the new trial."""
        self._next_press = None
        if hasattr(self.next_button, "reset"):
            self.next_button.reset()

    def _aspect_ratio(self) -> float:
        width, height = self._current_size()
        if height <= 0:
            return 1.0
        return float(width) / float(height)

    def _flip(self) -> None:
        if self._closed or self.win is None:
            raise RuntimeError("The PsychoPy window is already closed.")
        try:
            self._sample_pointer()
            self._sample_releases()
            self._sample_text()
        except Exception:
            self._logger.debug("Could not record an interaction.", exc_info=True)
        self.win.flip()

    def _release_escape_from_psychopy_quit(self) -> None:
        """Stop PsychoPy from quitting the window when Escape is pressed.

        A default install binds Escape to ``core.quit()``. Participants do
        not end the session. The operator stops it from the session page.
        """
        removed = False
        for kwargs in ({"name": "shutdown"}, {"key": "escape"}):
            try:
                self._event.globalKeys.remove(**kwargs)
                removed = True
            except Exception:
                continue
        if removed:
            self._logger.debug("Disabled PsychoPy's built-in Escape quit handler.")


def _load_psychopy() -> Tuple[Any, Any, Any, Any]:
    try:
        from psychopy import core, event, visual
        from psychopy.hardware import keyboard
    except ImportError as exc:
        raise ImportError(
            "PsychoPy is required to open the experiment window. "
            "From neuro_se_experiment/, install dependencies with: "
            "pip install -r requirements.txt"
        ) from exc
    return core, event, visual, keyboard


def _quiet_psychopy_console() -> None:
    """Keep PsychoPy's per-frame logs out of the experiment console."""
    try:
        from psychopy import logging as psychopy_logging

        psychopy_logging.console.setLevel(psychopy_logging.WARNING)
    except Exception:
        logging.getLogger("neuro_se.ui").debug(
            "Could not adjust PsychoPy console logging.",
            exc_info=True,
        )
