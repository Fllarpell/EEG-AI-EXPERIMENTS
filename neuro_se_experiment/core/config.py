"""Strict, code-defined settings for the Neuro-SE experiment.

Every color, timing, path, and hardware flag lives here so the experiment
loop and the managers stay free of magic numbers.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent
PILOT_TASKS_FILE = "assets/pilot_tasks.json"
PILOT_FIRST_TASK_ID = "S10"
BALANCED_PILOT_TASK_COUNT = 16
DEFAULT_PILOT_TASK_COUNT = BALANCED_PILOT_TASK_COUNT
MAX_PILOT_TASK_COUNT = 28


@dataclass(frozen=True)
class ExperimentConfig:
    """Immutable experiment settings.

    ``BG_COLOR`` is a dark neutral gray in PsychoPy's rgb space (-1..1).
    A mid-gray field keeps the pupillary light reflex from contaminating
    eye-tracking and EEG when the window opens.
    """

    # Preferred windowed size. Fullscreen follows the stimulus monitor.
    WINDOW_SIZE: Tuple[int, int] = (1280, 740)
    FULLSCREEN: bool = False
    BG_COLOR: Tuple[float, float, float] = (-0.8, -0.8, -0.8)
    # Markers, dummy EEG and dummy gaze all go out through LSL.
    # LabRecorder can connect while the window is already open.
    ENABLE_LSL: bool = True
    # Flip these off when the amp and the tracker are on the bench.
    # The live readers call the same start/stop blocks as the cloned
    # EEG-Experiment-Script (BrainVision RDA and EyeLink).
    USE_DUMMY_EEG: bool = True
    USE_DUMMY_EYETRACKER: bool = True
    EEG_HOST: str = "100.1.1.3"
    EEG_PORT: int = 51244
    EYELINK_HOST: str = "100.1.1.1"
    LINE_STYLE: str = "mono"
    # ``fit`` shrinks type until the whole snippet is on screen.
    # ``scroll`` keeps a readable size and moves with the wheel.
    CODE_LAYOUT: str = "fit"
    CODE_PHOTOS_DIR: str = "assets/code_photos"
    DATA_OUT_DIR: str = "data/"
    TASKS_FILE: str = "assets/tasks.json"
    PILOT_TASK_COUNT: int | None = None

    UNITS: str = "height"
    FONT_CODE: str = "Courier New"
    FONT_UI: str = "Arvo"
    CODE_COLOR: str = "white"
    CODE_LETTER_HEIGHT: float = 0.026
    # Achromatic gray. Yellow sits at the peak of the eye's brightness curve
    # and pulls a visual response that is not the task.
    PROMPT_COLOR: Tuple[float, float, float] = (0.62, 0.62, 0.62)
    PROMPT_TEXT: str = "Ошибок может не быть. Если нашли, укажите строки. Иначе оставьте поле пустым."
    PROMPT_LETTER_HEIGHT: float = 0.028
    INPUT_TEXT_COLOR: str = "black"
    INPUT_FILL_COLOR: str = "white"
    INPUT_PLACEHOLDER: str = "например 3, 7-9"
    BUTTON_TEXT: str = "Следующее задание"
    FINISH_BUTTON_TEXT: str = "Завершить"
    FORM_BUTTON_TEXT: str = "Далее"
    BUTTON_FILL_COLOR: Tuple[float, float, float] = (-0.2, -0.2, 0.1)
    BUTTON_TEXT_COLOR: str = "white"
    # Achromatic chip. A colored plaque pulls a visual response of its own.
    BADGE_FILL_COLOR: Tuple[float, float, float] = (-0.42, -0.42, -0.42)
    BADGE_TEXT_COLOR: Tuple[float, float, float] = (0.78, 0.78, 0.78)
    MARGIN: float = 0.04
    BUTTON_DEBOUNCE_SEC: float = 0.3
    INTER_TRIAL_BLANK_SEC: float = 2.5
    INTER_TRIAL_FIXATION_SEC: float = 1.5
    BADGE_INTRO_SEC: float = 1.0
    BADGE_MOVE_SEC: float = 0.4
    MAX_CODE_LINES: int = 60
    EXPERIMENT_ID: str = ""
    TRIALS_FILENAME: str = "trials.csv"
    PARTICIPANTS_FILENAME: str = "participants.csv"
    INSTRUCTION_TEXT: str = (
        "Ошибок может не быть. Если ошибок нет, оставьте поле ответа пустым.\n\n"
        "Введите номера строк и диапазоны через запятую, например 3, 7-9.\n"
        "На части заданий над кодом есть подпись об источнике.\n\n"
        "Пробел — начать"
    )
    INTAKE_ROLE_PROMPT: str = "Кто вы?\nстудент, джуниор или мидл"
    INTAKE_EXPERIENCE_PROMPT: str = "Опыт работы, в годах.\nЕсли опыта нет, введите 0."
    INTAKE_LANGUAGE_PROMPT: str = (
        "Опыт в языке заданий.\nНапример: Python, 2 года, пишу уверенно."
    )

    def resolve_path(self, relative: str) -> Path:
        """Resolve a config path against the experiment package root."""
        candidate = Path(relative)
        if candidate.is_absolute():
            return candidate
        return PROJECT_ROOT / candidate
