"""Entry point for the Neuro-SE experiment.

Run from this directory:

    python main.py

The operator console passes the same flags:

    python main.py --line-style rainbow --dummy-eeg --dummy-gaze
"""

from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path
from typing import Optional

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.config import BALANCED_PILOT_TASK_COUNT, DEFAULT_PILOT_TASK_COUNT, MAX_PILOT_TASK_COUNT, ExperimentConfig
from core.logger import setup_logger
from src.experiment import ExperimentAborted, ExperimentRunner


_INSTANCE_PORT = 18765


def _acquire_instance_lock() -> socket.socket:
    """Reserve a local port for the lifetime of the sole experiment process."""
    lock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        lock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        lock.bind(("127.0.0.1", _INSTANCE_PORT))
        lock.listen(1)
    except OSError as exc:
        lock.close()
        raise ExperimentAborted(
            "Another Neuro-SE experiment session is already running."
        ) from exc
    return lock


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Neuro-SE PsychoPy session")
    parser.add_argument("--line-style", choices=("mono", "rainbow"), default="mono")
    parser.add_argument("--dummy-eeg", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--dummy-gaze", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--lsl", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--fullscreen", action=argparse.BooleanOptionalAction, default=False)
    parser.add_argument("--experiment-id", default="")
    parser.add_argument("--code-layout", choices=("fit", "scroll"), default="fit")
    task_options = parser.add_mutually_exclusive_group()
    task_options.add_argument(
        "--task-count",
        type=int,
        default=DEFAULT_PILOT_TASK_COUNT,
        metavar="N",
        help=(f"Pilot size. {BALANCED_PILOT_TASK_COUNT} selects a balanced set including S10. "
              f"Other values (1–{MAX_PILOT_TASK_COUNT}) select random tasks plus S10."),
    )
    task_options.add_argument(
        "--editor-tasks", dest="task_count", action="store_const", const=None,
        help="Run the task list from the operator's editor.",
    )
    args = parser.parse_args()
    if args.task_count is not None and not 1 <= args.task_count <= MAX_PILOT_TASK_COUNT:
        parser.error(f"--task-count must be between 1 and {MAX_PILOT_TASK_COUNT}")
    return args


def main() -> None:
    """Build the runner and guarantee the window is closed on any failure."""
    args = parse_args()
    config = ExperimentConfig(
        ENABLE_LSL=args.lsl,
        USE_DUMMY_EEG=args.dummy_eeg,
        USE_DUMMY_EYETRACKER=args.dummy_gaze,
        LINE_STYLE=args.line_style,
        CODE_LAYOUT=args.code_layout,
        FULLSCREEN=args.fullscreen,
        EXPERIMENT_ID=args.experiment_id,
        PILOT_TASK_COUNT=args.task_count,
    )
    logger = setup_logger("neuro_se", config.resolve_path(config.DATA_OUT_DIR))
    runner: Optional[ExperimentRunner] = None
    instance_lock: Optional[socket.socket] = None
    try:
        instance_lock = _acquire_instance_lock()
        runner = ExperimentRunner(config, logger=logger)
        runner.run()
    except ExperimentAborted as exc:
        logger.info("%s", exc)
    except Exception:
        logger.exception("Experiment failed.")
        raise
    finally:
        if runner is not None:
            runner.shutdown()
        if instance_lock is not None:
            instance_lock.close()


if __name__ == "__main__":
    main()
