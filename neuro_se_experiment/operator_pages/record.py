"""What one experiment collected: answers, trials, signals, and its own log."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import altair as alt
import pandas as pd
import streamlit as st

from operator_pages.common import ROOT, tail
from src.session_series import load_session_series
from src.study_plan import (
    alignment_rows,
    answers_for_session,
    find_experiment,
    load_manifest,
    newest_hardware_dir,
    trials_for_session,
)

_TRIAL_COLUMNS = (
    "task_id",
    "final_input",
    "hit_count",
    "false_alarm_count",
    "miss_count",
    "total_duration_sec",
    "origin",
    "difficulty",
    "line_style",
)


def show_collected(experiment_id: str) -> None:
    """Render the record for the chosen participant, or the newest session."""
    st.subheader("Собранные данные")
    sessions = _sessions(experiment_id)
    if not sessions:
        if experiment_id:
            st.caption("По этому участнику записей ещё нет.")
        else:
            st.caption("Записей ещё нет. Они появятся здесь после сессии.")
        return
    labels = [item["session_id"] for item in sessions]
    selected_id = st.selectbox(
        "Сессия",
        options=labels,
        index=0,
        key=f"collected_session_{experiment_id or 'latest'}",
    )
    session = next(item for item in sessions if item["session_id"] == selected_id)
    _show_session(session)


def _sessions(experiment_id: str) -> List[Dict[str, Any]]:
    if experiment_id:
        card = find_experiment(ROOT, experiment_id)
        manifest = load_manifest(ROOT, experiment_id)
        participant = ""
        if card is not None:
            participant = str(card.get("participant_id", ""))
        st.write(f"Участник `{participant}` · эксперимент `{experiment_id}`")
        stored = list(manifest.get("sessions") or [])
        stored.reverse()
        return stored
    newest = newest_hardware_dir(ROOT)
    if newest is None:
        return []
    session_id = newest.name
    st.caption("Карточка не выбрана, показана последняя запись на диске.")
    return [
        {
            "session_id": session_id,
            "hardware_dir": str(newest),
            "log_path": str(newest / "experiment.log"),
            "trials_path": str(newest / "trials.csv"),
        }
    ]


def _show_session(session: Dict[str, Any]) -> None:
    session_id = str(session.get("session_id", ""))
    hardware = Path(str(session.get("hardware_dir", "")))
    st.caption(str(hardware))
    _machine(hardware)
    _answers(session_id)
    _trials(hardware, session_id)
    _alignment(hardware)
    _log(Path(str(session.get("log_path") or hardware / "experiment.log")))
    _files(hardware)


def _machine(hardware: Path) -> None:
    path = hardware / "machine.json"
    if not path.is_file():
        return
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return
    window = info.get("window") or {}
    st.markdown("**Компьютер**")
    st.write(
        f"{info.get('hostname', '')} · {info.get('os', '')} · Python {info.get('python', '')}"
    )
    st.write(
        f"Экран {window.get('screen_px') or window.get('screen')} · окно {window.get('points')} точек, "
        f"{window.get('pixels')} px · масштаб {window.get('scale')} · "
        f"{'полный экран' if window.get('fullscreen') else 'оконный режим'}"
    )


def _answers(session_id: str) -> None:
    payloads = answers_for_session(ROOT, session_id)
    st.markdown("**Опросник**")
    if not payloads:
        st.caption("Ответов опросника нет.")
        return
    for payload in payloads:
        source = payload.get("questionnaire") or ""
        st.caption(f"Набор: {source}. Участник: {payload.get('participant_id') or '—'}")
        if payload.get("gaia_6_score") is not None:
            st.write(f"Средний балл GAIA-6 — {payload['gaia_6_score']:.2f} из 7")
        for answer in payload.get("answers") or []:
            st.write(f"{answer.get('prompt', '')} — {answer.get('choice_text', '')}")


def _trials(hardware: Path, session_id: str) -> None:
    rows = trials_for_session(ROOT, hardware, session_id)
    st.markdown("**Задания**")
    if not rows:
        st.caption("Строк заданий нет.")
        return
    visible = [{key: row.get(key, "") for key in _TRIAL_COLUMNS} for row in rows]
    st.dataframe(visible, width="stretch", hide_index=True)
    st.caption(f"Заданий: {len(rows)}. Полные строки, включая клавиши, лежат в trials.csv этой сессии.")


def _alignment(hardware: Path) -> None:
    st.markdown("**Действия на сигналах**")
    if not hardware.is_dir():
        st.caption("Папки сессии нет.")
        return
    _charts(hardware)
    rows = [row for row in alignment_rows(hardware) if row.get("source") == "действие"]
    if not rows:
        st.caption("Журнала действий нет.")
        return
    st.dataframe(rows, width="stretch", hide_index=True)
    st.caption(
        "Время на графиках — секунды от первого отсчёта сессии. "
        "eeg_dt_ms и gaze_dt_ms — на сколько миллисекунд ближайший отсчёт позже действия."
    )


def _charts(hardware: Path) -> None:
    alt.data_transformers.disable_max_rows()
    series = load_session_series(hardware)
    eeg: pd.DataFrame = series["eeg"]
    gaze: pd.DataFrame = series["gaze"]
    events: pd.DataFrame = series["events"]
    gaze_info = series["gaze_info"]
    if eeg.empty and gaze.empty and events.empty and not gaze_info:
        st.caption("Сигналов и действий в этой сессии нет.")
        return
    together, gaze_time, gaze_path, eeg_chart, behavior = _build_charts(
        eeg, gaze, events, gaze_aligned=gaze_info.get("clock") != "relative",
    )
    overview, eyes, brain, actions = st.tabs(["Вместе", "Взгляд", "ЭЭГ", "Поведение"])
    with overview:
        st.caption("ЭЭГ, взгляд и действия на одной шкале. Сигналы сжаты к диапазону 0–1, чтобы их было видно рядом.")
        if together is None:
            st.caption("Для общей шкалы не хватает сигналов.")
        else:
            st.altair_chart(together, use_container_width=True)
    with eyes:
        if gaze_time is None:
            if gaze_info:
                st.caption(f"???????? ???? EyeLink {gaze_info['edf']}. {gaze_info.get('error', '')}")
            else:
                st.caption("????? ??????? ???.")
        else:
            if gaze_info:
                eye = "????? ????" if gaze_info["eye"] == "LEFT" else "?????? ????"
                st.caption(f"EyeLink {gaze_info['edf']} ? {eye}")
                if gaze_info["clock"] == "log":
                    st.caption("????? ?????????????? ????????? ? ?????????? ?? ??????? ??????? ??????.")
                elif gaze_info["clock"] == "relative":
                    st.caption("????? ??????? EyeLink ????????????? ?? ?????? ?????? ???????.")
            st.altair_chart(gaze_time, use_container_width=True)
            if gaze_path is not None:
                st.altair_chart(gaze_path, use_container_width=True)
    with brain:
        st.caption("Каналы ЭЭГ в единицах файла. Линии поверх — действия участника.")
        if eeg_chart is None:
            st.caption("Файла ЭЭГ нет.")
        else:
            st.altair_chart(eeg_chart, use_container_width=True)
    with actions:
        st.caption("Что человек сделал и в какую секунду: клик, клавиша, переход, ответ.")
        if behavior is None:
            st.caption("Отмеченных действий нет.")
        else:
            st.altair_chart(behavior, use_container_width=True)


def _build_charts(
    eeg: pd.DataFrame,
    gaze: pd.DataFrame,
    events: pd.DataFrame,
    *,
    gaze_aligned: bool = True,
) -> tuple[Any, Any, Any, Any, Any]:
    rules = _rules(events)
    together = _together(eeg, gaze if gaze_aligned else gaze.iloc[:0], rules)
    gaze_time = None
    gaze_path = None
    if not gaze.empty:
        melted = gaze.melt("t", value_vars=["x", "y", "pupil"], var_name="signal", value_name="value")
        gaze_time = (
            alt.Chart(melted)
            .mark_line()
            .encode(
                x=alt.X("t:Q", title="Секунды"),
                y=alt.Y("value:Q", title="Айтрекер"),
                color=alt.Color("signal:N", title="Сигнал"),
            )
            .properties(height=280)
        )
        if gaze_aligned and rules is not None:
            gaze_time = gaze_time + rules
        gaze_path = (
            alt.Chart(gaze)
            .mark_circle(size=30, opacity=0.7)
            .encode(
                x=alt.X("x:Q", title="X взгляда"),
                y=alt.Y("y:Q", title="Y взгляда", scale=alt.Scale(reverse=True)),
                color=alt.Color("t:Q", title="Секунды", scale=alt.Scale(scheme="viridis")),
                tooltip=["t:Q", "x:Q", "y:Q", "pupil:Q"],
            )
            .properties(height=320)
        )
    eeg_chart = None
    if not eeg.empty:
        eeg_chart = (
            alt.Chart(eeg)
            .mark_line()
            .encode(
                x=alt.X("t:Q", title="Секунды"),
                y=alt.Y("value:Q", title="ЭЭГ"),
                color=alt.Color("channel:N", title="Канал"),
            )
            .properties(height=320)
        )
        if rules is not None:
            eeg_chart = eeg_chart + rules
    behavior = None
    if not events.empty:
        behavior = (
            alt.Chart(events)
            .mark_circle(size=90)
            .encode(
                x=alt.X("t:Q", title="Секунды"),
                y=alt.Y("label:N", title=None),
                color=alt.Color("label:N", title="Действие"),
                tooltip=["t:Q", "label:N", "detail:N", "task_id:N"],
            )
            .properties(height=220)
        )
    return together, gaze_time, gaze_path, eeg_chart, behavior


def _rules(events: pd.DataFrame) -> Any:
    if events.empty:
        return None
    return (
        alt.Chart(events)
        .mark_rule(opacity=0.35)
        .encode(
            x="t:Q",
            color=alt.Color("label:N", title="Действие"),
            tooltip=["t:Q", "label:N", "detail:N"],
        )
    )


def _together(eeg: pd.DataFrame, gaze: pd.DataFrame, rules: Any) -> Any:
    pieces: List[pd.DataFrame] = []
    if not eeg.empty:
        mean = eeg.groupby("t", as_index=False)["value"].mean()
        pieces.append(_scaled(mean, "value", "ЭЭГ"))
    if not gaze.empty:
        pieces.append(_scaled(gaze, "x", "взгляд X"))
        pieces.append(_scaled(gaze, "y", "взгляд Y"))
    if not pieces:
        return None
    frame = pd.concat(pieces, ignore_index=True)
    chart = (
        alt.Chart(frame)
        .mark_line()
        .encode(
            x=alt.X("t:Q", title="Секунды от начала записи"),
            y=alt.Y("value:Q", title="0–1"),
            color=alt.Color("signal:N", title="Сигнал"),
        )
        .properties(height=320)
    )
    if rules is not None:
        chart = chart + rules
    return chart


def _scaled(frame: pd.DataFrame, column: str, name: str) -> pd.DataFrame:
    values = frame[column].astype(float)
    span = float(values.max() - values.min())
    scaled = values * 0.0 if span == 0 else (values - float(values.min())) / span
    return pd.DataFrame({"t": frame["t"], "value": scaled, "signal": name})


def _log(path: Path) -> None:
    st.markdown("**Журнал сессии**")
    if not path.is_file():
        st.caption("Отдельного журнала у этой сессии нет: она писалась в общий data/experiment.log.")
        return
    st.caption(str(path))
    st.code(tail(path, limit=80) or "(пусто)", language="text")


def _files(hardware: Path) -> None:
    st.markdown("**Файлы**")
    if not hardware.is_dir():
        return
    files = sorted(path for path in hardware.rglob("*") if path.is_file())
    if not files:
        st.caption("Папка пустая.")
        return
    lines = [f"{path.relative_to(hardware)}   {path.stat().st_size} байт" for path in files]
    st.code("\n".join(lines), language="text")
