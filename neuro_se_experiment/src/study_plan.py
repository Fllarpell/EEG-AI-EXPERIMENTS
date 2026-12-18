"""Participant cards and the end-of-session questionnaire.

The operator edits ``assets/experiments.json``. Each run appends a session
manifest and the answers under ``data/studies/<experiment_id>/``.
"""

from __future__ import annotations

import bisect
import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


def experiments_path(root: Path) -> Path:
    return root / "assets" / "experiments.json"


def questionnaire_path(root: Path) -> Path:
    return root / "assets" / "questionnaire.json"


def studies_dir(root: Path) -> Path:
    return root / "data" / "studies"


def load_experiments(root: Path) -> List[Dict[str, Any]]:
    path = experiments_path(root)
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        payload = payload.get("experiments", [])
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


def save_experiments(root: Path, experiments: List[Dict[str, Any]]) -> None:
    path = experiments_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps(experiments, ensure_ascii=False, indent=2) + "\n"
    if path.is_file() and path.read_text(encoding="utf-8") == encoded:
        return
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(encoded, encoding="utf-8")
    temporary.replace(path)


def find_experiment(root: Path, experiment_id: str) -> Optional[Dict[str, Any]]:
    for item in load_experiments(root):
        if str(item.get("experiment_id")) == experiment_id:
            return item
    return None


def next_participant_id(experiments: List[Dict[str, Any]]) -> str:
    taken = {str(item.get("participant_id", "")) for item in experiments}
    number = 1
    while f"P{number:03d}" in taken:
        number += 1
    return f"P{number:03d}"


def new_experiment(experiments: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "experiment_id": datetime.now().strftime("exp_%Y%m%d_%H%M%S"),
        "participant_id": next_participant_id(experiments),
        "notes": "",
        "questionnaire": [],
    }


QUESTION_TYPES = {
    "choice": "Выбор из вариантов",
    "choice_or_text": "Варианты или свой ответ",
    "text": "Только свободный ответ",
}

GAIA_INTRO = (
    "Пожалуйста, ответьте на следующие вопросы, касающиеся вашего отношения к искусственному интеллекту (ИИ). "
    "Здесь нет правильных или неправильных ответов. Нам важно ваше личное мнение.\n\n"
    "Нажмите пробел, чтобы перейти к вопросам."
)
_GAIA_PROMPTS = (
    "Насколько вы считаете, что ИИ сделает мир лучше?",
    "Насколько сильно вы хотели бы использовать технологии, основанные на ИИ?",
    "Насколько вы с оптимизмом ожидаете дальнейшего развития ИИ?",
    "Насколько вы верите в то, что ИИ способен помочь в решении глобальных проблем?",
    "Насколько положительные эмоции вы испытываете, когда думаете об ИИ?",
    "Насколько вы склонны предпочитать технологии с использованием ИИ технологиям без него?",
)
GAIA_IDS = tuple(f"gaia_{index}" for index in range(1, len(_GAIA_PROMPTS) + 1))
_GAIA_OPTIONS = ["1 (Совсем нет)", "2", "3", "4", "5", "6", "7 (В полной мере)"]
_DEMOGRAPHICS = (
    ("age", "Сколько вам полных лет?", range(1, 121), "dropdown"),
    ("experience_years", "Сколько у вас полных лет опыта программирования? Если опыта нет, выберите 0.",
     range(101), "dropdown"),
    ("gender", "Ваш пол?", ("Мужской", "Женский", "Другой", "Предпочитаю не отвечать"), "choice"),
    ("education", "Какой у вас уровень образования?",
     ("Бакалавр", "Магистр", "Другое", "Нет высшего образования"), "choice"),
    ("grade", "Какой у вас текущий грейд?",
     ("Стажёр", "Джун", "Джун+", "Миддл", "Миддл+", "Сеньор", "Сеньор+", "Тимлид", "Техлид", "Нет грейда"),
     "dropdown"),
    ("specialization", "Какая у вас основная специализация? Например, бэкенд, фронтенд или анализ данных.",
     (), "text"),
)


def question_type(question: Dict[str, Any]) -> str:
    value = question.get("answer_type")
    return value if isinstance(value, str) and value in QUESTION_TYPES else "choice"


def blank_question(index: int) -> Dict[str, Any]:
    return {
        "question_id": f"q{index}",
        "prompt": "",
        "options": ["", ""],
    }


def load_default_questionnaire(root: Path) -> List[Dict[str, Any]]:
    path = questionnaire_path(root)
    if not path.is_file():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, dict):
        payload = payload.get("questions", [])
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


def save_default_questionnaire(root: Path, questions: List[Dict[str, Any]]) -> None:
    path = questionnaire_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded = json.dumps({"questions": questions}, ensure_ascii=False, indent=2) + "\n"
    if path.is_file() and path.read_text(encoding="utf-8") == encoded:
        return
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(encoded, encoding="utf-8")
    temporary.replace(path)


def questions_for_session(
    root: Path, experiment: Optional[Dict[str, Any]]
) -> tuple[List[Dict[str, Any]], str]:
    """Use optional card or default questions, followed by the shared study questions."""
    protocol = [
        {"question_id": key, "prompt": prompt, "options": list(map(str, values)),
         "answer_type": answer_type}
        for key, prompt, values, answer_type in _DEMOGRAPHICS
    ] + [
        {"question_id": key, "prompt": prompt, "options": _GAIA_OPTIONS.copy(), "answer_type": "choice"}
        for key, prompt in zip(GAIA_IDS, _GAIA_PROMPTS)
    ]
    protocol_ids = {question["question_id"] for question in protocol}
    own = [question for question in usable_questions(experiment or {})
           if question["question_id"] not in protocol_ids]
    if own:
        return own + protocol, "card"
    default = usable_questions({"questionnaire": load_default_questionnaire(root)})
    return [question for question in default if question["question_id"] not in protocol_ids] + protocol, "default"


def usable_questions(experiment: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Keep usable prompts with up to six choices and optional free text."""
    ready: List[Dict[str, Any]] = []
    for item in experiment.get("questionnaire") or []:
        if not isinstance(item, dict):
            continue
        prompt = str(item.get("prompt", "")).strip()
        options = [str(option).strip() for option in item.get("options") or []]
        options = [option for option in options if option][:6]
        answer_type = question_type(item)
        if prompt and (options or answer_type != "choice"):
            ready.append(
                {
                    "question_id": str(item.get("question_id") or f"q{len(ready) + 1}"),
                    "prompt": prompt,
                    "options": [] if answer_type == "text" else options,
                    "answer_type": answer_type,
                }
            )
    return ready


def attach_session(root: Path, experiment_id: str, session_id: str, hardware_dir: Path) -> None:
    folder = studies_dir(root) / experiment_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "manifest.json"
    manifest: Dict[str, Any] = {"experiment_id": experiment_id, "sessions": []}
    if path.is_file():
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            manifest = loaded
            manifest.setdefault("sessions", [])
    experiment = find_experiment(root, experiment_id) or {}
    manifest["participant_id"] = experiment.get("participant_id", "")
    sessions = manifest["sessions"]
    if not any(item.get("session_id") == session_id for item in sessions):
        sessions.append(
            {
                "session_id": session_id,
                "hardware_dir": str(hardware_dir),
                "log_path": str(hardware_dir / "experiment.log"),
                "trials_path": str(hardware_dir / "trials.csv"),
                "started_at": datetime.now().isoformat(timespec="seconds"),
            }
        )
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_answers(
    root: Path,
    experiment_id: str,
    participant_id: str,
    session_id: str,
    answers: List[Dict[str, Any]],
    source: str = "default",
) -> Path:
    folder = studies_dir(root) / experiment_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"answers_{session_id}.json"
    payload = {
        "experiment_id": experiment_id,
        "participant_id": participant_id,
        "session_id": session_id,
        "questionnaire": source,
        "answers": answers,
    }
    gaia = {answer["question_id"]: answer.get("answer_value") for answer in answers
            if answer["question_id"] in GAIA_IDS}
    if all(type(gaia.get(key)) is int and 1 <= gaia[key] <= 7 for key in GAIA_IDS):
        payload["gaia_6_score"] = sum(gaia[key] for key in GAIA_IDS) / len(GAIA_IDS)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def load_manifest(root: Path, experiment_id: str) -> Dict[str, Any]:
    path = studies_dir(root) / experiment_id / "manifest.json"
    if not path.is_file():
        return {"experiment_id": experiment_id, "sessions": []}
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        return {"experiment_id": experiment_id, "sessions": []}
    loaded.setdefault("sessions", [])
    return loaded


def answers_for_session(root: Path, session_id: str) -> List[Dict[str, Any]]:
    folder = studies_dir(root)
    if not folder.is_dir():
        return []
    found: List[Dict[str, Any]] = []
    for path in sorted(folder.glob(f"*/answers_{session_id}.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            found.append(payload)
    return found


def trials_for_session(root: Path, hardware_dir: Path, session_id: str) -> List[Dict[str, str]]:
    local = hardware_dir / "trials.csv"
    rows = _csv_rows(local if local.is_file() else root / "data" / "trials.csv")
    if local.is_file():
        return rows
    return [row for row in rows if row.get("session_id") == session_id]


def newest_hardware_dir(root: Path) -> Optional[Path]:
    candidates: List[Path] = []
    hardware = root / "data" / "hardware"
    studies = studies_dir(root)
    if hardware.is_dir():
        candidates.extend(path for path in hardware.iterdir() if path.is_dir())
    if studies.is_dir():
        candidates.extend(path for path in studies.glob("*/sessions/*") if path.is_dir())
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def _csv_rows(path: Path) -> List[Dict[str, str]]:
    if not path.is_file():
        return []
    with path.open(encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def list_answer_files(root: Path, experiment_id: str) -> List[Path]:
    folder = studies_dir(root) / experiment_id
    if not folder.is_dir():
        return []
    return sorted(folder.glob("answers_*.json"))


def alignment_rows(hardware_dir: Path, limit: int = 200) -> List[Dict[str, str]]:
    """Line actions up with the nearest EEG sample and gaze sample.

    All three files use ``time.time()``. Mouse moves stay out of the table.
    Clicks keep the pixel position that was stored with the event.
    """
    eeg_times = _eeg_times(hardware_dir / "eeg" / "datablocks.csv")
    gaze_times, gaze_xy = _gaze_samples(hardware_dir / "gaze" / "gaze.csv")
    rows: List[Dict[str, str]] = []
    behavior = hardware_dir / "behavior" / "interactions.jsonl"
    if behavior.is_file():
        for line in behavior.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("kind") == "mouse_move":
                continue
            stamp = _float(event.get("t_unix"))
            label = " ".join(
                part
                for part in (
                    str(event.get("kind", "")),
                    str(event.get("key") or event.get("button") or ""),
                    str(event.get("region") or ""),
                    str(event.get("action") or ""),
                )
                if part
            )
            point = ""
            if event.get("x_screen") is not None and event.get("y_screen") is not None:
                point = f"{event.get('x_screen')},{event.get('y_screen')}"
            elif event.get("x_px") is not None and event.get("y_px") is not None:
                point = f"{event.get('x_px')},{event.get('y_px')}"
            gaze_x, gaze_y, gaze_dt = _nearest_gaze(gaze_times, gaze_xy, stamp)
            rows.append(
                {
                    "t": _stamp(stamp),
                    "source": "действие",
                    "event": label,
                    "x_px": point,
                    "gaze_x": gaze_x,
                    "gaze_y": gaze_y,
                    "gaze_dt_ms": gaze_dt,
                    "eeg_dt_ms": _nearest_dt(eeg_times, stamp),
                }
            )
    gaze = hardware_dir / "gaze" / "gaze_events.csv"
    if gaze.is_file():
        with gaze.open(encoding="utf-8", newline="") as handle:
            for record in csv.DictReader(handle):
                stamp = _float(record.get("timestamp"))
                rows.append(
                    {
                        "t": _stamp(stamp),
                        "source": "взгляд",
                        "event": " ".join(
                            part
                            for part in (
                                str(record.get("event", "")),
                                str(record.get("detail", "")),
                            )
                            if part
                        ),
                        "x_px": "",
                        "gaze_x": str(record.get("x") or ""),
                        "gaze_y": str(record.get("y") or ""),
                        "gaze_dt_ms": "",
                        "eeg_dt_ms": _nearest_dt(eeg_times, stamp),
                    }
                )
    rows.sort(key=lambda item: item["t"])
    if len(rows) > limit:
        return rows[-limit:]
    return rows


def _eeg_times(path: Path) -> List[float]:
    if not path.is_file():
        return []
    times: List[float] = []
    with path.open(encoding="utf-8", errors="replace") as handle:
        for line in handle:
            parts = line.split(",", 2)
            if len(parts) < 2:
                continue
            stamp = _float(parts[1])
            if stamp is not None:
                times.append(stamp)
    return times


def _gaze_samples(path: Path) -> tuple[List[float], List[tuple[str, str]]]:
    times: List[float] = []
    points: List[tuple[str, str]] = []
    if not path.is_file():
        return times, points
    with path.open(encoding="utf-8", newline="") as handle:
        for record in csv.DictReader(handle):
            stamp = _float(record.get("timestamp"))
            if stamp is None:
                continue
            times.append(stamp)
            points.append((str(record.get("x") or ""), str(record.get("y") or "")))
    return times, points


def _nearest_dt(times: List[float], stamp: Optional[float]) -> str:
    if stamp is None or not times:
        return ""
    found = _nearest_index(times, stamp)
    if found is None:
        return ""
    return f"{(times[found] - stamp) * 1000:.1f}"


def _nearest_gaze(
    times: List[float], points: List[tuple[str, str]], stamp: Optional[float]
) -> tuple[str, str, str]:
    if stamp is None or not times:
        return "", "", ""
    found = _nearest_index(times, stamp)
    if found is None:
        return "", "", ""
    x_pos, y_pos = points[found]
    return x_pos, y_pos, f"{(times[found] - stamp) * 1000:.1f}"


def _nearest_index(times: List[float], stamp: float) -> Optional[int]:
    index = bisect.bisect_left(times, stamp)
    choices = [item for item in (index - 1, index) if 0 <= item < len(times)]
    if not choices:
        return None
    return min(choices, key=lambda item: abs(times[item] - stamp))


def _float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _stamp(value: Any) -> str:
    try:
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return str(value or "")
