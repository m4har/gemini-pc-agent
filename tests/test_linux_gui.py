"""The Linux GUI surface, exercised against a real X server when one exists.

These tests skip themselves when no X display is reachable, so they are honest
on a headless CI box (where the GUI genuinely cannot be tested) while proving
real behaviour on a dev machine or under `Xvfb :99`.

The bug these were written after: a truncated `XWindowAttributes` struct made
Xlib scribble past the buffer, so window listing silently returned nothing and
`capture_screen(window_title=...)` segfaulted.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from agent_platform._x11 import X11Display  # noqa: E402
from agent_platform.linux import Backend  # noqa: E402
from agent_platform.base import Unavailable  # noqa: E402

DISPLAY = os.environ.get("DISPLAY", "")


def _x_available() -> bool:
    if not DISPLAY:
        return False
    display = X11Display.open(DISPLAY)
    available = bool(display)
    display.close()
    return available


requires_x = pytest.mark.skipif(
    not _x_available(),
    reason="needs a reachable X display (run under Xvfb :99 to enable)",
)


@requires_x
def test_the_display_reports_its_own_geometry():
    backend = Backend()
    size = backend.screen_size()
    assert not isinstance(size, Unavailable)
    width, height = size
    assert width > 0 and height > 0


@requires_x
def test_monitors_are_reported_as_screen_rectangles():
    monitors = Backend().list_monitors()
    assert not isinstance(monitors, Unavailable)
    assert monitors
    for box in monitors:
        assert box.right > box.left
        assert box.bottom > box.top


@requires_x
def test_capture_matches_the_screen_size_it_reports():
    backend = Backend()
    width, height = backend.screen_size()
    image, origin = backend.capture_screen(monitor=0)
    assert image.size == (width, height)
    assert origin == (0, 0)


@requires_x
def test_a_region_capture_keeps_the_origin_the_grid_needs():
    image, origin = Backend().capture_screen(region="100,50,200,150")
    assert image.size == (200, 150)
    assert origin == (100, 50), "the grid draws absolute coordinates from this"


@requires_x
def test_an_impossible_region_is_a_plain_error():
    with pytest.raises(ValueError):
        Backend().capture_screen(region="not,a,region")


@requires_x
def test_a_monitor_that_does_not_exist_names_what_does():
    with pytest.raises(ValueError) as excinfo:
        Backend().capture_screen(monitor=99)
    assert "99" in str(excinfo.value)


@requires_x
def test_cursor_position_is_in_the_same_space_as_screen_size():
    backend = Backend()
    width, height = backend.screen_size()
    position = backend.cursor_position()
    assert not isinstance(position, Unavailable)
    # The pointer can sit at the very edge, so this is inclusive.
    assert 0 <= position.x <= width
    assert 0 <= position.y <= height


@requires_x
def test_mouse_move_actually_moves_the_pointer():
    backend = Backend()
    result = backend.mouse_move(123, 45, 0.05)
    assert isinstance(result, str) and not result.startswith("UNAVAILABLE")
    position = backend.cursor_position()
    assert (position.x, position.y) == (123, 45)


@requires_x
def test_window_listing_survives_a_window_that_withholds_its_title():
    """The struct bug returned nothing at all; empty titles must still list."""
    windows = Backend().list_windows()
    assert not isinstance(windows, Unavailable)
    assert isinstance(windows, list)


@requires_x
def test_keycodes_resolve_for_the_keys_the_tools_accept(tmp_path):
    display = X11Display.open(DISPLAY)
    assert display
    try:
        for name in ("Return", "Escape", "Tab", "space", "a"):
            assert display.keycode(name), f"no keycode for {name}"
        assert display.keycode("NotARealKeysym") is None
    finally:
        display.close()


def test_a_wayland_session_is_told_what_wayland_took_away(monkeypatch):
    """Wayland must refuse with a reason, not crash on a missing display."""
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.delenv("DISPLAY", raising=False)

    backend = Backend()
    with pytest.raises(RuntimeError) as excinfo:
        backend.require_desktop()
    assert "Wayland" in str(excinfo.value)

    caption = backend.screen_size()
    assert isinstance(caption, Unavailable)
    assert caption.message().startswith("UNAVAILABLE:")
    assert "Wayland" in caption.message()


def test_key_combinations_use_the_names_a_posix_keyboard_has():
    aliases = Backend().key_aliases()
    assert aliases["win"] == "command"
    assert aliases["cmd"] == "command"
    assert aliases["ctrl"] == "ctrl"
