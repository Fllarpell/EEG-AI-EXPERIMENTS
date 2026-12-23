"""Session launcher. Task editing lives on its own page."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Optional

import streamlit as st

from core.config import BALANCED_PILOT_TASK_COUNT, DEFAULT_PILOT_TASK_COUNT, MAX_PILOT_TASK_COUNT
from operator_pages.common import (
    ROOT,
    inject_css,
    launch,
    request_code_layout,
    request_display,
    stop_process,
)
from operator_pages.record import show_collected
from src.study_plan import load_experiments, new_experiment, save_experiments


def _card_for_launch(experiment_id: str) -> str:
    """«Без карточки» means this launch belongs to a new participant."""
    if experiment_id:
        return experiment_id
    experiments = load_experiments(ROOT)
    created = new_experiment(experiments)
    experiments.append(created)
    save_experiments(ROOT, experiments)
    st.session_state.pending_experiment = created["experiment_id"]
    return created["experiment_id"]


def main() -> None:
    inject_css()
    if "proc" not in st.session_state:
        st.session_state.proc = None
    pending = st.session_state.pop("pending_experiment", None)
    if pending:
        st.session_state.session_experiment = pending

    live_default = os.environ.get('NEURO_SE_LIVE_DEFAULT') == '1'

    st.markdown(
        """
        <div class="hero">
          <p class="kicker">Neuro-SE · пульт оператора</p>
          <h1>Сессия</h1>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown(
        '<p><a href="/tasks" target="_blank">Открыть редактор заданий отдельным окном</a></p>'
        '<p><a href="/experiments" target="_blank">Открыть карточки участников отдельным окном</a></p>',
        unsafe_allow_html=True,
    )

    controls, hardware = st.columns([1.1, 1.0], gap="large")
    proc: Optional[subprocess.Popen[bytes]] = st.session_state.proc
    running = proc is not None and proc.poll() is None

    with controls:
        st.subheader("Запуск")
        task_set = st.radio(
            "Набор заданий", ("Пилот", "Из редактора"), horizontal=True, disabled=running
        )
        task_count = None
        if task_set == "Пилот":
            task_count = st.selectbox(
                "Размер пилота",
                options=range(1, MAX_PILOT_TASK_COUNT + 1),
                index=DEFAULT_PILOT_TASK_COUNT - 1,
                format_func=lambda count: (
                    "16 заданий с балансировкой" if count == BALANCED_PILOT_TASK_COUNT
                    else f"{count} случайных + тренировочное"
                ),
                key="pilot_task_count",
                disabled=running,
            )
            if task_count == BALANCED_PILOT_TASK_COUNT:
                st.caption("Всего 16, включая S10. По 2 задания на сочетание ошибок, бакета McCabe и плашки.")
            else:
                st.caption(f"Сначала тренировочное, затем {task_count} случайных. Всего {task_count + 1}.")
        line_style = st.radio(
            "Вид кода",
            options=("mono", "rainbow"),
            format_func=lambda value: "Однотонный" if value == "mono" else "Радужные скобки",
            horizontal=True,
            key="line_style",
        )
        fullscreen = False
        if not running:
            fullscreen = st.toggle("Полный экран при запуске", value=False, key="start_fullscreen")
        code_layout = st.radio(
            "Длинный код",
            options=("fit", "scroll"),
            format_func=lambda value: "Весь код на одном экране" if value == "fit" else "Прокрутка",
            horizontal=True,
            key="code_layout",
        )
        st.caption(
            "«Весь код» уменьшает шрифт, пока фрагмент не поместится. "
            "«Прокрутка» оставляет читаемый размер: колёсико, Page Up и Page Down. "
            "Смена во время задания не стирает введённый ответ."
        )
        dummy_eeg = st.toggle("Заглушка ЭЭГ", value=not live_default, key="dummy_eeg")
        dummy_gaze = st.toggle("Заглушка айтрекера", value=not live_default, key="dummy_gaze")
        use_lsl = st.toggle("Маркеры и потоки LSL", value=True, key="use_lsl")
        cards = load_experiments(ROOT)
        card_labels = {
            "": "Без карточки",
            **{
                str(item["experiment_id"]): f"{item.get('participant_id', '')} · {item['experiment_id']}"
                for item in cards
            },
        }
        experiment_id = st.selectbox(
            "Участник",
            options=list(card_labels),
            format_func=lambda value: card_labels[value],
            key="session_experiment",
        )
        st.caption("«Без карточки» в момент запуска создаёт нового участника и привязывает сессию к нему.")
        if running:
            st.success("Процесс сессии запущен.")
            full, windowed = st.columns(2)
            show_full = full.button("Полный экран", use_container_width=True)
            show_window = windowed.button("В окно", use_container_width=True)
            if show_full or show_window:
                try:
                    request_display(proc, show_full)
                except OSError as exc:
                    st.error(f"Не удалось передать команду окну PsychoPy. {exc}")
            if st.session_state.get("applied_code_layout") != (proc, code_layout):
                try:
                    request_code_layout(proc, code_layout)
                except OSError as exc:
                    st.error(f"Не удалось сменить показ кода. {exc}")
                else:
                    st.session_state.applied_code_layout = (proc, code_layout)
            if st.button("Остановить сессию", type="primary", use_container_width=True):
                try:
                    stopped = stop_process(proc)
                except OSError as exc:
                    st.error(f"Не удалось передать команду остановки. {exc}")
                else:
                    if stopped:
                        st.session_state.proc = None
                        st.rerun()
                    st.info("Команда остановки отправлена. Если открыта калибровка EyeLink, завершите её.")
        else:
            if st.button("Открыть окно PsychoPy", type="primary", use_container_width=True):
                st.session_state.proc = launch(
                    line_style,
                    dummy_eeg,
                    dummy_gaze,
                    use_lsl,
                    fullscreen,
                    _card_for_launch(experiment_id),
                    code_layout,
                    task_count=task_count,
                )
                st.rerun()
        st.markdown(
            """
            <div class="note">
            <b>Участник</b><br>
            На экране только задание. Пробел начинает сессию.<br>
            Остановить может только кнопка на этой странице.
            </div>
            """,
            unsafe_allow_html=True,
        )

    with hardware:
        st.subheader("Устройства")
        st.markdown(
            """
            | Поток LSL | Что это |
            | --- | --- |
            | `NeuroSE_Markers` | старт, задание, клавиша |
            | `NeuroSE_EEG` | отсчёты ЭЭГ |
            | `NeuroSE_Gaze` | x, y, зрачок у заглушки; живой трекер пишет EDF |
            """
        )
        st.caption(
            "Живые приборы: BrainVision RDA `100.1.1.3:51244`, EyeLink `100.1.1.1`. "
            "Заглушку айтрекера выключить до открытия окна: сначала появятся экраны камеры и калибровки, затем задания."
        )
        st.markdown("**Скрипты**")
        if sys.platform == "win32":
            st.code("start.bat\nstart.bat live", language="bat")
            st.caption(
                "Обе команды открывают пульт. В режиме live заглушки выключены по умолчанию. "
                "Выберите количество заданий и откройте окно PsychoPy."
            )
        else:
            st.code(
                "\n".join(
                    [
                        "cd neuro_se_experiment",
                        ".venv/bin/streamlit run operator_app.py --server.port 8765",
                        ".venv/bin/python main.py",
                        ".venv/bin/python main.py --no-dummy-eeg --no-dummy-gaze",
                        ".venv/bin/python hardware/rda_client.py",
                    ]
                ),
                language="bash",
            )
            st.caption(
                "Пульт — вторая команда. Сессия с заглушками — третья. "
                "Живые ЭЭГ и айтрекер — четвёртая. Пятая пишет только усилитель в текущую папку."
            )
    _collected()


@st.fragment(run_every=2)
def _collected() -> None:
    chosen = str(st.session_state.get("session_experiment") or "")
    current = st.session_state.get("proc")
    if current is not None and current.poll() is None:
        st.info("Окно PsychoPy ещё открыто. Данные ниже обновляются по ходу сессии.")
    show_collected(chosen)


main()
