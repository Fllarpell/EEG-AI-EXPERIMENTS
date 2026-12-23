from collections import Counter
import logging

import pytest

from core.config import DEFAULT_PILOT_TASK_COUNT, ExperimentConfig
from src.experiment import ExperimentRunner
from src.data_manager import DataManager
from src.pilot_balance import mccabe_bucket, mccabe_score
from src.stimulus_format import parse_reported_lines, score_bug_lines


def test_default_pilot_balances_all_eight_cells(tmp_path):
    runner = ExperimentRunner.__new__(ExperimentRunner)
    runner._config = ExperimentConfig(
        TASKS_FILE="assets/pilot_tasks.json",
        PILOT_TASK_COUNT=DEFAULT_PILOT_TASK_COUNT,
        DATA_OUT_DIR=str(tmp_path),
    )
    runner._logger = logging.getLogger(__name__)
    runner.data_manager = DataManager(runner._config, runner._logger)
    for _ in range(10):
        tasks = runner._session_tasks()
        assert len({task.task_id for task in tasks}) == len(tasks) == 16
        assert tasks[0].task_id == "S10"
        counts = Counter(
            (task.has_bug, mccabe_bucket(mccabe_score(task.code_text)), task.label_text)
            for task in tasks
        )
        assert len(counts) == 8
        assert set(counts.values()) == {2}


def test_line_ranges_are_inclusive_and_count_extra_lines():
    answer = parse_reported_lines("13–18, 15, 20", max_line=25)
    assert answer == [13, 14, 15, 16, 17, 18, 20]
    assert score_bug_lines(answer, [13, 14, 15, 16]) == (4, 3, 0)
    assert parse_reported_lines(" ", max_line=25) == []
    assert parse_reported_lines("строки 3 и 7") == [3, 7]


@pytest.mark.parametrize("answer", ["9-7", "4-", "0-2", "7-26", "текст"])
def test_invalid_answer_is_rejected(answer):
    with pytest.raises(ValueError):
        parse_reported_lines(answer, max_line=25)
