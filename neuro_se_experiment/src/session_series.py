"""Chart-ready series for one session folder.

EEG, gaze and behavior share ``time.time()``. Charts use seconds from the
earliest sample in the folder, so a click lines up with the signal under it.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, Dict, Iterable, List, Optional

import pandas as pd

_EVENT_LABELS = {
    "mouse_down": "клик",
    "key_down": "клавиша",
    "next_accepted": "дальше",
    "question_choice": "ответ",
    "question_text": "свой ответ",
    "tour_page": "инструкция",
    "tour_finished": "старт",
    "blank_start": "пауза",
    "fixation_start": "фиксация взгляда",
}
_EEG_POINTS = 1500
_GAZE_POINTS = 4000


def load_session_series(hardware: Path) -> Dict[str, Any]:
    """Return downsampled EEG, gaze and the actions worth marking."""
    channels = _channel_names(hardware / "eeg" / "properties.json")
    eeg = _read_eeg(hardware / "eeg" / "datablocks.csv", channels)
    gaze = _read_gaze(hardware / "gaze" / "gaze.csv")
    gaze_info: Dict[str, Any] = {}
    if gaze.empty:
        gaze, gaze_info = _read_session_edf(hardware, gaze)
    events = _read_events(hardware / "behavior" / "interactions.jsonl")
    aligned_gaze = gaze_info.get("clock") != "relative"
    t0 = _origin(eeg, gaze if aligned_gaze else gaze.iloc[:0], events)
    for frame in (eeg, gaze, events):
        if frame is gaze and not aligned_gaze:
            frame["t"] = frame["t_abs"]
        elif frame.empty or t0 is None:
            frame["t"] = []
        else:
            frame["t"] = frame["t_abs"] - t0
    return {"eeg": eeg, "gaze": gaze, "events": events, "t0": t0, "gaze_info": gaze_info}


def _read_session_edf(hardware: Path, empty: pd.DataFrame) -> tuple[pd.DataFrame, Dict[str, Any]]:
    files = sorted((hardware / "gaze").glob("*.edf"))
    if not files:
        return empty, {}
    edf = next((path for path in files if path.stem == hardware.name[-6:]), files[0])
    info: Dict[str, Any] = {"edf": edf.name}
    converter = shutil.which("edf2asc")
    if not converter and os.name == "nt":
        candidate = Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
        candidate /= "SR Research/EyeLink/EDF_Access_API/Example/edf2asc.exe"
        if candidate.is_file():
            converter = str(candidate)
    if not converter:
        return empty, {**info, "error": "EDF2ASC ?? ??????."}
    try:
        version = edf.stat()
        rows, eye, start, sync = _convert_edf(edf.resolve(), version.st_mtime_ns, version.st_size, converter)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return empty, {**info, "error": f"?? ??????? ????????? EDF: {exc}"}
    if not rows:
        return empty, {**info, "error": "? EDF ??? ???????? ? ???????????? ???????."}
    if sync is not None:
        tracker_ms, unix = sync
        clock = "message"
    else:
        logged = _logged_recording_start(hardware / "experiment.log")
        tracker_ms = start if start is not None else rows[0][0]
        unix = logged if logged is not None else 0.0
        clock = "log" if logged is not None else "relative"
    frame = pd.DataFrame(rows, columns=["t_abs", "x", "y", "pupil"])
    frame["t_abs"] = unix + (frame["t_abs"] - tracker_ms) / 1000
    return frame, {**info, "clock": clock, "eye": eye}


@lru_cache(maxsize=8)
def _convert_edf(
    path: Path, _mtime_ns: int, _size: int, converter: str
) -> tuple[list[tuple[float, float, float, float]], str, Optional[float], Optional[tuple[float, float]]]:
    """Decode a version of the EDF into chart samples using a private ASC file."""
    with TemporaryDirectory(prefix="neuro-se-edf-") as directory:
        result = subprocess.run(
            [converter, "-ftime", "-p", directory, str(path)],
            capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        asc = Path(directory) / path.with_suffix(".asc").name
        # The Windows SDK build can report -1 even after a complete export.
        confirmed = b"Converted successfully:" in result.stdout
        if not asc.is_file() or (result.returncode and not confirmed):
            raise ValueError(f"EDF2ASC ?????????? ? ????? {result.returncode}.")
        with asc.open(encoding="ascii", errors="replace") as handle:
            return _read_asc_samples(handle)


def _read_asc_samples(
    lines: Iterable[str],
) -> tuple[list[tuple[float, float, float, float]], str, Optional[float], Optional[tuple[float, float]]]:
    samples = {"LEFT": [], "RIGHT": []}
    eyes = ()
    start = None
    sync = None
    for line in lines:
        fields = line.split()
        if not fields:
            continue
        tag = fields[0]
        if tag == "START" and start is None:
            start = _float(fields[1]) if len(fields) > 1 else None
        elif fields[:2] == ["SAMPLES", "GAZE"]:
            eyes = tuple(eye for eye in samples if eye in fields)
        elif tag == "END":
            eyes = ()
        elif tag == "MSG" and fields[2:3] == ["NEURO_SE_UNIX"] and len(fields) == 4:
            tracker_ms, unix = map(_float, (fields[1], fields[3]))
            if tracker_ms is not None and unix is not None and math.isfinite(tracker_ms) and math.isfinite(unix):
                sync = (tracker_ms, unix)
        elif eyes and tag[0].isdigit():
            tracker_ms = _float(tag)
            if tracker_ms is None or not math.isfinite(tracker_ms):
                continue
            for index, eye in enumerate(eyes):
                first = 1 + 3 * index
                if len(fields) < first + 3:
                    continue
                x, y, pupil = map(_float, fields[first:first + 3])
                if x is not None and y is not None and math.isfinite(x) and math.isfinite(y):
                    samples[eye].append((tracker_ms, x, y, pupil if pupil is not None else math.nan))
    eye = max(samples, key=lambda item: len(samples[item]))
    rows = samples[eye]
    step = max(1, math.ceil(len(rows) / _GAZE_POINTS))
    return rows[::step], eye, start, sync


def _logged_recording_start(path: Path) -> Optional[float]:
    if not path.is_file():
        return None
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if " | [EYELINK] recording file, link, events and samples" in line:
                stamp = line.split(" | ", 1)[0].replace(",", ".")
                try:
                    return datetime.fromisoformat(stamp).timestamp()
                except ValueError:
                    continue
    return None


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
