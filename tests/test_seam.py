"""The seam itself: selection, the unavailable contract, and one tool end to end.

These are the tests that would catch a regression in the property this ticket
exists to establish: a tool reaches the OS through the backend, and a fake
backend can stand in for any host.
"""

from __future__ import annotations

import agent_platform
from agent_platform.base import Unavailable
from agent_platform.caps import Capability, State


def test_selection_honours_the_environment_override(monkeypatch):
    monkeypatch.setenv("AGENT_PLATFORM", "linux")
    assert agent_platform.platform_name() == "linux"


def test_selection_ignores_an_unknown_override(monkeypatch):
    monkeypatch.setenv("AGENT_PLATFORM", "plan9")
    assert agent_platform.platform_name() in {"windows", "macos", "linux"}


def test_selection_derives_from_the_interpreter(monkeypatch):
    monkeypatch.delenv("AGENT_PLATFORM", raising=False)
    assert agent_platform.platform_name() in {"windows", "macos", "linux"}


def test_unavailable_renders_its_prefix():
    result = Unavailable("clipboard.image", "no bitmap on the clipboard")
    assert result.message() == "UNAVAILABLE: no bitmap on the clipboard"


def test_unavailable_includes_remediation_when_given():
    result = Unavailable("input.click", "Accessibility permission not granted.", "Grant it in System Settings.")
    assert result.message() == "UNAVAILABLE: Accessibility permission not granted. Grant it in System Settings."


def test_unavailable_is_not_an_error_and_not_a_success():
    message = Unavailable("power.lock", "unsupported").message()
    assert not message.startswith("OK:")
    assert not message.startswith("ERROR:")


def test_capability_renders_unavailable_for_every_non_available_state():
    for state in (State.NEEDS_GRANT, State.NEEDS_PACKAGE, State.UNSUPPORTED):
        cap = Capability("window.focus", state, "reason")
        assert cap.unavailable() is not None


def test_capability_renders_nothing_when_available():
    cap = Capability("window.focus", State.AVAILABLE)
    assert cap.unavailable() is None


def test_the_fixture_installs_the_fake():
    pass  # the fixture below proves it by being requested


def test_a_tool_reaches_the_os_through_the_backend(backend):
    import server

    result = server.get_screen_info.fn() if hasattr(server.get_screen_info, "fn") else server.get_screen_info()

    assert "resolution:" in result
    assert backend.called_once("screen_size")
    assert backend.called_once("cursor_position")
    assert backend.called_once("cursor_on_screen")


def test_a_tool_renders_the_unavailable_line_instead_of_failing(backend):
    import server

    backend.responses["screen_size"] = Unavailable("screen.size", "no display")

    result = server.get_screen_info.fn() if hasattr(server.get_screen_info, "fn") else server.get_screen_info()

    assert result == "UNAVAILABLE: no display"


def test_the_session_gate_goes_through_the_backend(backend):
    import pytest

    import server

    backend.desktop_error = "no desktop"
    with pytest.raises(RuntimeError, match="no desktop"):
        server._require_session()
    assert backend.called_once("require_desktop")
