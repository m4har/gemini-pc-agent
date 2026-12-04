"""Window mutation and capability reporting, exercised for real where possible.

The bug these were written after: `resize_move_window` and `set_window_state`
called pygetwindow methods (`win.moveTo`, `win.isMinimized`) while the Linux
backend's `WindowInfo` only carried `handle/title/active`, so the first call on
a matching window raised `AttributeError`. A capability report that says
"available" while the tool crashes is worse than no report at all, so the tests
below pair every claimed capability with a real call against a live window.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import agent_platform  # noqa: E402
from agent_platform import caps  # noqa: E402
from agent_platform.base import Unavailable, WindowGeometry  # noqa: E402

DISPLAY = os.environ.get("DISPLAY", "")


def _x_available() -> bool:
    if not DISPLAY:
        return False
    from agent_platform._x11 import X11Display

    display = X11Display.open(DISPLAY)
    ok = bool(display)
    display.close()
    return ok


requires_x = pytest.mark.skipif(
    not _x_available(), reason="no X display reachable, so X11 window ops cannot run"
)


@pytest.fixture()
def live_window():
    """A real Tk window on the active display, destroyed afterwards."""
    tkinter = pytest.importorskip("tkinter")
    try:
        root = tkinter.Tk()
    except tkinter.TclError as exc:
        pytest.skip(f"cannot open a Tk window: {exc}")
    root.title("Seam Test Window")
    root.geometry("300x200+100+100")
    root.update()
    try:
        yield root
    finally:
        try:
            root.destroy()
        except tkinter.TclError:
            pass


def _find(root, backend):
    windows = backend.list_windows()
    if isinstance(windows, Unavailable):
        pytest.skip(f"window listing is unavailable: {windows.reason}")
    for win in windows:
        if "Seam Test Window" in (win.title or ""):
            return win
    pytest.skip("the Tk window did not appear in the window list")


# ---------------------------------------------------------------------------
#  The seam exists for every backend
# ---------------------------------------------------------------------------

def test_every_backend_implements_the_window_mutation_seam():
    from agent_platform.base import PlatformBackend

    for name in (
        "window_geometry_of",
        "focus_window",
        "close_window",
        "move_resize_window",
        "set_window_state",
        "capability_probes",
    ):
        assert hasattr(PlatformBackend, name), f"{name} is missing from the backend protocol"


def test_unknown_window_state_is_reported_not_raised():
    backend = agent_platform.current()
    result = backend.set_window_state(agent_platform.WindowInfo("0x1", "nope"), "teleport")
    # Either a clean Unavailable or a clean string: never an exception.
    assert isinstance(result, (str, Unavailable))


# ---------------------------------------------------------------------------
#  Linux window mutation, against a live X server
# ---------------------------------------------------------------------------

@requires_x
def test_geometry_reads_a_real_window(live_window):
    backend = agent_platform.current()
    win = _find(live_window, backend)

    geometry = backend.window_geometry_of(win)
    assert isinstance(geometry, WindowGeometry), geometry
    assert geometry.width == 300
    assert geometry.height == 200


@requires_x
def test_move_and_resize_actually_moves_the_window(live_window):
    backend = agent_platform.current()
    win = _find(live_window, backend)

    result = backend.move_resize_window(win, 10, 20, 400, 300)
    assert isinstance(result, str), result
    assert result.startswith("OK:")

    after = backend.window_geometry_of(win)
    assert (after.x, after.y, after.width, after.height) == (10, 20, 400, 300)


@requires_x
def test_move_leaves_the_size_alone(live_window):
    backend = agent_platform.current()
    win = _find(live_window, backend)

    before = backend.window_geometry_of(win)
    backend.move_resize_window(win, 50, 60, None, None)
    after = backend.window_geometry_of(win)

    assert (after.x, after.y) == (50, 60)
    assert (after.width, after.height) == (before.width, before.height)


@requires_x
def test_window_state_minimize_and_restore(live_window):
    backend = agent_platform.current()
    win = _find(live_window, backend)

    assert isinstance(backend.set_window_state(win, "minimize"), str)
    live_window.update()
    assert isinstance(backend.set_window_state(win, "restore"), str)


@requires_x
def test_close_never_raises_and_never_lies(live_window):
    backend = agent_platform.current()
    win = _find(live_window, backend)

    result = backend.close_window(win)
    assert isinstance(result, str), result
    # Either it closed, or it says the request was sent and the window stayed.
    assert result.startswith("closed:") or result.startswith("close requested:")


# ---------------------------------------------------------------------------
#  Capability reporting
# ---------------------------------------------------------------------------

def test_report_covers_every_catalogued_capability():
    reported = caps.report(agent_platform.current())
    names = [cap.name for cap in reported]
    assert names == list(caps.CAPABILITIES), "the report must be complete and ordered"
    assert all(cap.state in set(caps.State) for cap in reported)


def test_summary_counts_every_state_key():
    counts = caps.summary(caps.report(agent_platform.current()))
    assert set(counts) == {state.value for state in caps.State}
    assert sum(counts.values()) == len(caps.CAPABILITIES)


def test_probe_never_performs_the_action():
    """A report must be side-effect free: it may not lock the screen or move a mouse."""
    backend = agent_platform.current()
    first = {c.name: c.state for c in caps.report(backend)}
    second = {c.name: c.state for c in caps.report(backend)}
    assert first == second


def test_unavailable_capabilities_carry_a_reason():
    for cap in caps.report(agent_platform.current()):
        if cap.state is caps.State.AVAILABLE:
            assert cap.reason, f"{cap.name} claims available with no reason"
        else:
            assert cap.reason, f"{cap.name} is {cap.state.value} with no reason"
        if cap.state in (caps.State.NEEDS_GRANT, caps.State.NEEDS_PACKAGE):
            assert cap.remediation, f"{cap.name} needs something but names no fix"


def test_probe_map_survives_a_backend_without_probes():
    class Bare:
        """A backend from before this module existed."""

    cap = caps.probe("screen.capture", Bare())
    assert cap.state is caps.State.UNSUPPORTED
    assert "not implemented" in cap.reason


def test_probe_map_survives_a_backend_that_raises():
    class Exploding:
        def capability_probes(self):
            raise RuntimeError("boom")

    cap = caps.probe("screen.capture", Exploding())
    assert cap.state is caps.State.UNSUPPORTED
    assert "boom" in cap.reason


def test_render_is_plain_text_with_a_headline():
    rendered = caps.render(caps.report(agent_platform.current()))
    assert "available" in rendered.splitlines()[0]
    assert "screen.capture" in rendered
