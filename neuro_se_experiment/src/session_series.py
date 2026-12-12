"""Chart-ready series for one session folder.

EEG, gaze and behavior share ``time.time()``. Charts use seconds from the
earliest sample in the folder, so a click lines up with the signal under it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd

_EVENT_LABELS = {
    "mouse_down": "клик",
    "key_down": "клавиша",
    "next_accepted": "дальше",
    "question_choice": "ответ",
    "tour_page": "инструкция",
    "tour_finished": "старт",
}
_EEG_POINTS = 1500
_GAZE_POINTS = 4000


def load_session_series(hardware: Path) -> Dict[str, Any]:
    """Return downsampled EEG, gaze and the actions worth marking."""
    channels = _channel_names(hardware / "eeg" / "properties.json")
    eeg = _read_eeg(hardware / "eeg" / "datablocks.csv", channels)
    gaze = _read_gaze(hardware / "gaze" / "gaze.csv")
    events = _read_events(hardware / "behavior" / "interactions.jsonl")
    t0 = _origin(eeg, gaze, events)
    for frame in (eeg, gaze, events):
        if frame.empty or t0 is None:
            frame["t"] = []
        else:
            frame["t"] = frame["t_abs"] - t0
    return {"eeg": eeg, "gaze": gaze, "events": events, "t0": t0}


def _channel_names(path: Path) -> List[str]:
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    names = payload.get("channel_names") if isinstance(payload, dict) else None
    if not isinstance(names, list):
        return []
    return [str(name) for name in names]


def _read_eeg(path: Path, channels: List[str]) -> pd.DataFrame:
    samples: List[List[float]] = []
    if path.is_file():
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                parts = line.strip().rstrip(";").split(",")
                if len(parts) < 3:
                    continue
                stamp = _float(parts[1])
                if stamp is None:
                    continue
                values = [_float(item) for item in parts[2:]]
                if any(item is None for item in values):
                    continue
                samples.append([stamp, *[float(item) for item in values]])
    if not samples:
        return pd.DataFrame(columns=["t_abs", "channel", "value"])
    width = max(len(row) for row in samples) - 1
    names = list(channels)
    while len(names) < width:
        names.append(f"ch{len(names) + 1}")
    step = max(1, len(samples) // _EEG_POINTS)
    kept = samples[::step]
    rows: List[Dict[str, float | str]] = []
    for sample in kept:
        stamp = float(sample[0])
        for index, value in enumerate(sample[1:]):
            rows.append({"t_abs": stamp, "channel": names[index], "value": float(value)})
    return pd.DataFrame(rows)


def _read_gaze(path: Path) -> pd.DataFrame:
    rows: List[Dict[str, float]] = []
    if not path.is_file():
        return pd.DataFrame(columns=["t_abs", "x", "y", "pupil"])
    import csv

    with path.open(encoding="utf-8", newline="") as handle:
        for record in csv.DictReader(handle):
            stamp = _float(record.get("timestamp"))
            x_pos = _float(record.get("x"))
            y_pos = _float(record.get("y"))
            pupil = _float(record.get("pupil"))
            if None in (stamp, x_pos, y_pos):
                continue
            rows.append(
                {
                    "t_abs": float(stamp),
                    "x": float(x_pos),
                    "y": float(y_pos),
                    "pupil": float(pupil or 0.0),
                }
            )
    if not rows:
        return pd.DataFrame(columns=["t_abs", "x", "y", "pupil"])
    step = max(1, len(rows) // _GAZE_POINTS)
    return pd.DataFrame(rows[::step])


def _read_events(path: Path) -> pd.DataFrame:
    columns = ["t_abs", "kind", "label", "detail", "x_screen", "y_screen", "task_id"]
    if not path.is_file():
        return pd.DataFrame(columns=columns)
    rows: List[Dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = str(event.get("kind") or "")
        label = _EVENT_LABELS.get(kind)
        if label is None:
            continue
        stamp = _float(event.get("t_unix"))
        if stamp is None:
            continue
        detail = " ".join(
            part
            for part in (
                str(event.get("key") or event.get("button") or ""),
                str(event.get("region") or ""),
                str(event.get("text") or ""),
                str(event.get("task_id") or ""),
            )
            if part
        )
        rows.append(
            {
                "t_abs": stamp,
                "kind": kind,
                "label": label,
                "detail": detail or label,
                "x_screen": _float(event.get("x_screen")),
                "y_screen": _float(event.get("y_screen")),
                "task_id": str(event.get("task_id") or ""),
            }
        )
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows)


def _origin(*frames: pd.DataFrame) -> Optional[float]:
    stamps = [float(frame["t_abs"].min()) for frame in frames if not frame.empty]
    if not stamps:
        return None
    return min(stamps)


def _float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
