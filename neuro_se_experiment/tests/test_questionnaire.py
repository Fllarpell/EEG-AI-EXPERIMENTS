import json
import logging
from unittest.mock import Mock

from core.config import ExperimentConfig
from src.experiment import ExperimentRunner
from src.study_plan import GAIA_IDS


def test_shared_questionnaire_saves_profile_and_gaia_answers(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.PROJECT_ROOT", tmp_path)
    ui = Mock()
    ui.poll_keystrokes.return_value = [{"key_name": "space"}]
    ui.take_question_choice.side_effect = [29, 5, 3, 1, 8, None, *([3] * len(GAIA_IDS))]
    ui.take_question_text.return_value = "Бэкенд"
    runner = ExperimentRunner(
        ExperimentConfig(ENABLE_LSL=False),
        ui_manager=ui,
        logger=logging.getLogger(__name__),
    )
    runner._gaze = Mock()

    runner._run_questionnaire("test")

    path = tmp_path / "data" / "studies" / "default" / "answers_test.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    answers = {answer["question_id"]: answer for answer in payload["answers"]}
    assert tuple(answers) == ("age", "experience_years", "gender", "education", "grade", "specialization", *GAIA_IDS)
    assert answers["age"]["answer_value"] == 30
    assert answers["experience_years"]["answer_value"] == 5
    assert answers["gender"]["choice_text"] == "Предпочитаю не отвечать"
    assert answers["education"]["choice_text"] == "Магистр"
    assert answers["grade"]["choice_text"] == "Техлид"
    assert answers["specialization"]["answer_type"] == "text"
    assert answers["specialization"]["choice_text"] == "Бэкенд"
    assert payload["gaia_6_score"] == 4.0
    grade_question = ui.begin_question.call_args_list[4]
    assert grade_question.kwargs["dropdown"]
    assert len(grade_question.args[1]) == 10
