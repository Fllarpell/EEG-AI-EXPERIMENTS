"""Display regressions that can be checked without fullscreen or lab hardware."""

import inspect
import io
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from operator_pages.common import request_code_layout, request_display
from src.machine_info import window_geometry
from src.stimulus_format import (
    bracket_paint,
    clamp_scroll,
    format_numbered_code,
    paginate_code,
    wrap_code,
)


@pytest.mark.parametrize("size", [(1024, 768), (1280, 1024), (1366, 768), (1920, 1080), (2560, 1440)])
def test_paginated_source_fits_and_round_trips(size):
    source = inspect.getsource(bracket_paint)
    lines = format_numbered_code(source).splitlines()
    width, height = size
    cells = int((width - height * 0.16) / (20 * 0.62))
    rows = wrap_code(lines, cells)
    capacity = int(height * 0.52 / (20 * 1.32))
    pages = paginate_code(rows, capacity)
    restored = [""] * len(lines)
    assert len(pages) > 1
    assert [row for page in pages for row in page] == rows
    for page in pages:
        assert 0 < len(page) <= capacity
        for row in page:
            assert row.start == len(restored[row.line])
            assert row.indent + row.end - row.start <= cells
            restored[row.line] += lines[row.line][row.start:row.end]
    assert restored == lines


def test_wrapped_line_stays_together_unless_longer_than_page():
    lines = format_numbered_code("first()\nsecond()\nreturn " + "x" * 24).splitlines()
    pages = paginate_code(wrap_code(lines, 22), 3)
    assert [[r.line for r in page] for page in pages] == [[0, 1], [2, 2, 2]]
    rows = wrap_code(format_numbered_code("return " + "x" * 400).splitlines(), 22)
    pages = paginate_code(rows, 3)
    assert len(pages) > 2
    assert all(0 < len(page) <= 3 for page in pages)
    assert [r for page in pages for r in page] == rows


def test_geometry_on_second_display():
    screens = [
        dict(x=0, y=0, width=1280, height=800),
        dict(x=1280, y=0, width=1920, height=1080, pixel_width=1920, pixel_height=1080),
    ]
    handle = SimpleNamespace(get_size=lambda: (1920, 1080), get_location=lambda: (1280, 0))
    win = SimpleNamespace(size=(1920, 1080), fullscr=True, backend=SimpleNamespace(winHandle=handle))
    with patch("src.machine_info.list_screens", return_value=screens):
        geometry = window_geometry(win)
    assert geometry["screen"] == geometry["screen_px"] == [1920, 1080]
    assert geometry["fullscreen"] is True


def test_operator_targets_existing_session():
    proc = Mock(stdin=io.BytesIO())
    proc.poll.return_value = None
    request_display(proc, True)
    request_display(proc, False)
    request_code_layout(proc, "fit")
    request_code_layout(proc, "scroll")
    assert proc.stdin.getvalue() == b"fullscreen\nwindowed\ncode-fit\ncode-scroll\n"


def test_scroll_stays_inside_the_snippet():
    assert clamp_scroll(-3, 40, 8) == 0
    assert clamp_scroll(100, 40, 8) == 32
    assert clamp_scroll(4, 10, 20) == 0
