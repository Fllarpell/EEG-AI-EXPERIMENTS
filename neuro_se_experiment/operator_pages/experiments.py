"""Participant cards: identity, questionnaire, and the record of a run."""

from __future__ import annotations

from typing import Any, Dict, List

import streamlit as st

from operator_pages.common import ROOT, inject_css
from src.study_plan import (
    QUESTION_TYPES,
    blank_question,
    question_type,
    load_default_questionnaire,
    load_experiments,
    new_experiment,
    save_default_questionnaire,
    save_experiments,
)


def main() -> None:
    inject_css()
    st.markdown(
        """
        <div class="hero">
          <p class="kicker">Neuro-SE · участники</p>
          <h1>Эксперименты</h1>
        </div>
        """,
        unsafe_allow_html=True,
    )
    _default_editor()
    st.divider()
    experiments = load_experiments(ROOT)
    with st.sidebar:
        if st.button("Новый участник", width="stretch"):
            created = new_experiment(experiments)
            experiments.append(created)
            save_experiments(ROOT, experiments)
            st.session_state.experiment_radio = created["experiment_id"]
            st.rerun()
        if not experiments:
            st.caption("Карточек ещё нет.")
            return
        labels = {
            item["experiment_id"]: f"{item.get('participant_id', '')}  {item['experiment_id']}"
            for item in experiments
        }
        selected_id = st.radio(
            "Карточка",
            options=list(labels),
            format_func=lambda value: labels[value],
            key="experiment_radio",
        )
    selected = next(item for item in experiments if item["experiment_id"] == selected_id)
    _edit(experiments, selected)
    _record(selected)


def _default_editor() -> None:
    st.subheader("Дополнительные вопросы")
    st.caption(
        "В конце каждой сессии участник отвечает на вопросы о возрасте, опыте программирования, "
        "поле, образовании, грейде и специализации, а затем заполняет GAIA-6. "
        "Здесь можно добавить вопросы, которые будут показаны перед ними. "
        "Вопросы из карточки участника заменяют дополнительные вопросы из этого списка."
    )
    questions = load_default_questionnaire(ROOT)
    edited, structure = _question_editor("default", questions)
    save_default_questionnaire(ROOT, edited)
    if structure:
        st.rerun()


def _edit(experiments: List[Dict[str, Any]], selected: Dict[str, Any]) -> None:
    experiment_id = selected["experiment_id"]
    participant_id = st.text_input(
        "ID участника",
        value=str(selected.get("participant_id", "")),
        key=f"pid_{experiment_id}",
    ).strip()
    notes = st.text_area(
        "Заметка",
        value=str(selected.get("notes", "")),
        key=f"notes_{experiment_id}",
        height=80,
    )
    st.subheader("Свой опросник")
    st.caption(
        "Необязательно. Эти вопросы добавляются перед общей анкетой для этого участника. "
        "До шести вариантов, пустые строки скрыты."
    )
    if st.button("Удалить карточку", key=f"drop_{experiment_id}"):
        experiments = [item for item in experiments if item["experiment_id"] != experiment_id]
        save_experiments(ROOT, experiments)
        st.session_state.pop("experiment_radio", None)
        st.rerun()
    questions = list(selected.get("questionnaire") or [])
    edited, structure = _question_editor(experiment_id, questions)

    taken = {
        str(item.get("participant_id", "")).strip()
        for item in experiments
        if item["experiment_id"] != experiment_id
    }
    if participant_id and participant_id in taken:
        st.error("Такой ID участника уже есть у другой карточки.")
        return
    updated = dict(selected)
    updated["participant_id"] = participant_id or selected.get("participant_id", "")
    updated["notes"] = notes
    updated["questionnaire"] = edited
    replaced = [updated if item["experiment_id"] == experiment_id else item for item in experiments]
    save_experiments(ROOT, replaced)
    if structure:
        st.rerun()


def _question_editor(key_prefix: str, questions: List[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], bool]:
    structure = False
    if st.button("Добавить вопрос", key=f"add_{key_prefix}"):
        questions = list(questions)
        questions.append(blank_question(len(questions) + 1))
        structure = True
    edited: List[Dict[str, Any]] = []
    removed = False
    for index, question in enumerate(questions):
        question_id = str(question.get("question_id") or f"q{index + 1}")
        st.markdown(f"**Вопрос {index + 1}**")
        prompt = st.text_input(
            "Текст",
            value=str(question.get("prompt", "")),
            key=f"prompt_{key_prefix}_{question_id}",
        )
        answer_type = st.selectbox(
            "Тип ответа",
            options=list(QUESTION_TYPES),
            index=list(QUESTION_TYPES).index(question_type(question)),
            format_func=QUESTION_TYPES.__getitem__,
            key=f"type_{key_prefix}_{question_id}",
        )
        stored = [str(option) for option in question.get("options") or []][:6]
        options = stored + [""] * (6 - len(stored))
        if answer_type != "text":
            columns = st.columns(2)
            for option_index in range(6):
                with columns[option_index % 2]:
                    options[option_index] = st.text_input(
                        f"Вариант {option_index + 1}",
                        value=options[option_index],
                        key=f"opt_{key_prefix}_{question_id}_{option_index}",
                    )
        move_left, move_right, remove = st.columns(3)
        with move_left:
            up = st.button("Выше", key=f"up_{key_prefix}_{question_id}", disabled=index == 0)
        with move_right:
            down = st.button(
                "Ниже",
                key=f"down_{key_prefix}_{question_id}",
                disabled=index == len(questions) - 1,
            )
        with remove:
            deleted = st.button("Убрать вопрос", key=f"del_{key_prefix}_{question_id}")
        if deleted:
            removed = True
            continue
        edited.append(
            {
                "question_id": question_id,
                "prompt": prompt,
                "options": options,
                "answer_type": answer_type,
                "_up": up,
                "_down": down,
            }
        )
    if any(item.get("_up") for item in edited):
        edited = _swap(edited, -1)
        structure = True
    elif any(item.get("_down") for item in edited):
        edited = _swap(edited, 1)
        structure = True
    if removed:
        structure = True
    for item in edited:
        item.pop("_up", None)
        item.pop("_down", None)
    return edited, structure


def _swap(questions: List[Dict[str, Any]], direction: int) -> List[Dict[str, Any]]:
    for index, item in enumerate(questions):
        if direction < 0 and item.get("_up") and index > 0:
            questions[index - 1], questions[index] = questions[index], questions[index - 1]
            break
        if direction > 0 and item.get("_down") and index < len(questions) - 1:
            questions[index + 1], questions[index] = questions[index], questions[index + 1]
            break
    return questions


def _record(selected: Dict[str, Any]) -> None:
    from operator_pages.record import show_collected

    show_collected(str(selected["experiment_id"]))


main()
