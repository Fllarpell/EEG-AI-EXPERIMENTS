"""Timestamped record of everything the participant does with mouse and keyboard.

Each line is one JSON object. ``t_unix`` is ``time.time()``, the same clock
the EEG writer uses, so a later pass can line this file up with the amplifier
and the eye tracker. Mouse moves stay in the file. Clicks, keys, and the
Next button also get a short LSL marker when a sink is attached.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

ERASE_KEYS = {"backspace", "delete"}
ENTER_KEYS = {"return", "num_enter"}
NAVIGATION_KEYS = {
    "left",
    "right",
    "up",
    "down",
    "home",
    "end",
    "pageup",
    "pagedown",
    "tab",
}


def key_action(name: str) -> str:
    """Group a key by what it does to the answer."""
    if name in ERASE_KEYS:
        return "erase"
    if name in ENTER_KEYS:
        return "enter"
    if name in NAVIGATION_KEYS:
        return "navigate"
    if name in {"lshift", "rshift", "lctrl", "rctrl", "lalt", "ralt", "lmeta", "rmeta"}:
        return "modifier"
    return "type"


class InteractionLog:
    """Append-only JSONL file. Every write is flushed."""

    def __init__(self, path: Path, logger: logging.Logger) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = path.open("a", encoding="utf-8")
        self._logger = logger
        self._logger.info("BEGIN behavior-log path=%s", path)

    def write(self, event: Dict[str, Any]) -> None:
        payload = dict(event)
        payload.setdefault("t_unix", time.time())
        self._handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._handle.flush()

    def note_machine(self, info: Dict[str, Any]) -> None:
        """Write the computer and display description beside this log."""
        path = self.path.parent.parent / "machine.json"
        encoded = json.dumps(info, ensure_ascii=False, indent=2) + "\n"
        if path.is_file() and path.read_text(encoding="utf-8") == encoded:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(encoded, encoding="utf-8")
        window = info.get("window") or {}
        self.write({"kind": "display_geometry", "window": window})
        self._logger.info(
            "Machine host=%s os=%s screen=%s screen_px=%s window_pt=%s framebuffer_px=%s scale=%s fullscreen=%s origin_pt=%s",
            info.get("hostname", ""),
            info.get("os", ""),
            window.get("screen"),
            window.get("screen_px"),
            window.get("points"),
            window.get("pixels"),
            window.get("scale"),
            window.get("fullscreen"),
            window.get("origin_pt"),
        )

    def close(self) -> None:
        if self._handle.closed:
            return
        self._logger.info("END behavior-log path=%s", self.path)
        self._handle.close()


def marker_for(event: Dict[str, Any]) -> Optional[str]:
    """Short LSL label for a discrete action. Moves are too frequent."""
    kind = str(event.get("kind", ""))
    if kind == "mouse_move":
        return None
    region = str(event.get("region") or "-")
    name = str(event.get("key") or event.get("button") or "-")
    action = str(event.get("action") or "-")
    return f"beh {kind} {name} {region} {action}"


MarkerSink = Callable[[str], None]
