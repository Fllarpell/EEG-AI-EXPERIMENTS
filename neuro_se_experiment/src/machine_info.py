"""Display and computer facts used to turn pointer units into screen pixels.

PsychoPy reports the pointer in height units. The framebuffer on a retina
display is larger than the window the operator sees, and the eye tracker
uses the screen. Each session updates ``machine.json`` on display changes, and every
pointer event carries the sizes that were used to place it.
"""

from __future__ import annotations

import json
import platform
import socket
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def list_screens() -> List[Dict[str, int]]:
    """Screens in the same pixels pyglet uses for the window."""
    try:
        import pyglet

        display = pyglet.canvas.get_display()
        screens = []
        for screen in display.get_screens():
            entry = {"x": int(screen.x), "y": int(screen.y),
                     "width": int(screen.width), "height": int(screen.height)}
            if sys.platform == "win32":
                # Display mode uses physical pixels even under Windows DPI scaling.
                mode = screen.get_mode()
                if mode:
                    entry.update(pixel_width=int(mode.width), pixel_height=int(mode.height))
            screens.append(entry)
        return screens
    except Exception:
        if sys.platform == "win32":
            import ctypes

            user = ctypes.windll.user32
            return [
                {
                    "x": 0,
                    "y": 0,
                    "width": int(user.GetSystemMetrics(0)),
                    "height": int(user.GetSystemMetrics(1)),
                }
            ]
        return []


def is_fullscreen(win: Any) -> bool:
    handle = getattr(getattr(win, "backend", None), "winHandle", None)
    cocoa = getattr(handle, "_nswindow", None)
    # The green macOS window button changes NSWindow, outside PsychoPy.
    return bool(win.fullscr or (cocoa and int(cocoa.styleMask()) & (1 << 14)))


def window_geometry(win: Any) -> Dict[str, Any]:
    """Points, framebuffer pixels, and where the window sits on the desktop."""
    handle = getattr(getattr(win, "backend", None), "winHandle", None)
    unit = _pair(getattr(win, "size", (0, 0)))
    points = unit
    pixels = unit
    origin = [0, 0]
    if handle is not None:
        if hasattr(handle, "get_size"):
            points = _pair(handle.get_size())
        if hasattr(handle, "get_framebuffer_size"):
            pixels = _pair(handle.get_framebuffer_size())
        if hasattr(handle, "get_location"):
            origin = list(_pair(handle.get_location()))
    scale = (pixels[0] / points[0]) if points[0] else 1.0
    screens = list_screens()

    def overlap(candidate: Dict[str, int]) -> int:
        x, y = origin
        w, h = points
        sx, sy = candidate["x"], candidate["y"]
        return (max(0, min(x + w, sx + candidate["width"]) - max(x, sx))
                * max(0, min(y + h, sy + candidate["height"]) - max(y, sy)))

    screen = max(screens, key=overlap) if screens else {"width": points[0], "height": points[1]}
    return {
        "points": list(points),
        "pixels": list(pixels),
        "unit_px": list(unit),
        "scale": round(float(scale), 4),
        "origin_pt": origin,
        "fullscreen": is_fullscreen(win),
        "screen": [int(screen.get("width", 0)), int(screen.get("height", 0))],
        "screen_px": ([screen["pixel_width"], screen["pixel_height"]]
                      if "pixel_width" in screen else None),
        "screens": screens,
        "pointer_origin": "top-left, y down",
    }


def collect(win: Any = None) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "collected_at": datetime.now().isoformat(timespec="seconds"),
        "hostname": socket.gethostname(),
        "os": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "screens": list_screens(),
        "window": window_geometry(win) if win is not None else None,
    }
    return info


def save_machine(path: Path, info: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def map_pointer(x_pos: float, y_pos: float, geometry: Dict[str, Any]) -> Dict[str, float]:
    """Height-unit pointer to framebuffer pixels and to the desktop.

    ``x_px`` and ``y_px`` are framebuffer pixels of the window, origin at the
    top-left, y growing downward. ``x_pt`` and ``y_pt`` are the same point in
    the window's own pixels (the size pyglet reports). ``x_screen`` and
    ``y_screen`` add the window's top-left corner on the desktop.
    """
    unit_w, unit_h = _ints(geometry.get("unit_px"), (1, 1))
    fb_w, fb_h = _ints(geometry.get("pixels"), (unit_w, unit_h))
    pt_w, pt_h = _ints(geometry.get("points"), (unit_w, unit_h))
    origin_x, origin_y = _ints(geometry.get("origin_pt"), (0, 0))
    aspect = (unit_w / unit_h) if unit_h else 1.0
    x_unit = (x_pos / aspect + 0.5) * unit_w
    y_unit_down = unit_h - (y_pos + 0.5) * unit_h
    scale_x = (fb_w / unit_w) if unit_w else 1.0
    scale_y = (fb_h / unit_h) if unit_h else 1.0
    x_px = x_unit * scale_x
    y_px = y_unit_down * scale_y
    to_pt_x = (pt_w / fb_w) if fb_w else 1.0
    to_pt_y = (pt_h / fb_h) if fb_h else 1.0
    x_pt = x_px * to_pt_x
    y_pt = y_px * to_pt_y
    return {
        "x_px": round(x_px, 1),
        "y_px": round(y_px, 1),
        "x_pt": round(x_pt, 1),
        "y_pt": round(y_pt, 1),
        "x_screen": round(origin_x + x_pt, 1),
        "y_screen": round(origin_y + y_pt, 1),
        "scale": round(float(geometry.get("scale") or 1.0), 4),
        "win_w": float(fb_w),
        "win_h": float(fb_h),
        "screen_w": float(_ints(geometry.get("screen"), (0, 0))[0]),
        "screen_h": float(_ints(geometry.get("screen"), (0, 0))[1]),
    }


def _pair(value: Any) -> Tuple[int, int]:
    try:
        return int(value[0]), int(value[1])
    except (TypeError, ValueError, IndexError):
        return 0, 0


def _ints(value: Any, fallback: Tuple[int, int]) -> Tuple[int, int]:
    pair = _pair(value if isinstance(value, (list, tuple)) else fallback)
    if pair == (0, 0):
        return fallback
    return pair
