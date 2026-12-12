"""Behavior-log lines stay machine readable without opening a window."""

import json
from pathlib import Path

from src.interaction_log import InteractionLog, key_action, marker_for


def test_key_actions() -> None:
    assert key_action("backspace") == "erase"
    assert key_action("delete") == "erase"
    assert key_action("return") == "enter"
    assert key_action("num_enter") == "enter"
    assert key_action("left") == "navigate"
    assert key_action("a") == "type"
    assert key_action("lshift") == "modifier"


def test_markers_skip_moves_and_keep_clicks() -> None:
    assert marker_for({"kind": "mouse_move"}) is None
    text = marker_for(
        {"kind": "mouse_down", "button": "right", "region": "code", "action": "click"}
    )
    assert text == "beh mouse_down right code click"


def test_log_flushes_one_json_object_per_line(tmp_path: Path) -> None:
    path = tmp_path / "behavior" / "interactions.jsonl"
    log = InteractionLog(path, __import__("logging").getLogger("test-behavior"))
    log.write({"kind": "mouse_down", "region": "answer", "button": "left", "x": 0.1, "y": -0.2})
    log.close()
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert row["kind"] == "mouse_down"
    assert row["region"] == "answer"
    assert isinstance(row["t_unix"], float)
