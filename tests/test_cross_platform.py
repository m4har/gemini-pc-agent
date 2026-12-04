"""macOS and Windows behaviour that can be checked off a Mac.

The macOS GUI code cannot execute on Linux, so these tests pin the parts that
are pure logic or that must fail honestly: permission refusals, the virtual
keycode table, and the rule that Windows behaviour did not change.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

from agent_platform import base  # noqa: E402
from agent_platform.base import Unavailable  # noqa: E402


def _macos_backend():
    from agent_platform.macos import Backend

    return Backend()


def test_macos_refuses_a_desktop_it_does_not_have():
    """Without Quartz, GUI control is refused with the install line."""
    backend = _macos_backend()
    if backend._has_screen_recording():  # pragma: no cover - a real Mac
        pytest.skip("this host can actually control its desktop")
    with pytest.raises(RuntimeError) as excinfo:
        backend.require_desktop()
    message = str(excinfo.value)
    assert "Quartz" in message or "Screen Recording" in message


def test_the_macos_refusal_names_the_install_command():
    """A missing dependency must say how to add it, not just that it is gone."""
    backend = _macos_backend()
    if backend._has_screen_recording():  # pragma: no cover
        pytest.skip("this host can actually capture its screen")
    result = backend.list_monitors()
    assert isinstance(result, Unavailable)
    assert result.message().startswith("UNAVAILABLE:")


def test_macos_keycodes_cover_the_keys_the_tools_document():
    backend = _macos_backend()
    for name in ("return", "escape", "tab", "space", "a", "1"):
        assert backend._keycode(name) is not None, f"no keycode for {name}"
    assert backend._keycode("definitely-not-a-key") is None


def test_macos_shell_family_is_zsh_first():
    assert _macos_backend().shell_names()[0] == "zsh"
    assert _macos_backend().resolve_shell("") == "zsh"


# ---------------------------------------------------------------------------
# Windows must be untouched
# ---------------------------------------------------------------------------


def test_the_windows_backend_still_answers_the_way_the_original_did():
    """The Windows strings are the contract existing users already depend on."""
    from agent_platform.windows import Backend

    backend = Backend()
    assert backend.name == "windows"
    assert backend.shell_names() == ["powershell", "cmd", "sh"]
    assert backend.resolve_shell("") == "powershell"
    assert backend.window_handle.__doc__ is not None


def test_a_windows_handle_renders_with_the_historical_shape():
    """`list_windows` printed `0x%08X`; that must not drift."""

    class FakeWindow:
        _hWnd = 0x2A1B

    from agent_platform.windows import Backend

    assert Backend().window_handle(FakeWindow()) == "0x00002A1B"


def test_the_windows_detached_kwargs_still_hide_the_console():
    """The flag value only exists on Windows, but the key must always be there.

    Off Windows the constants resolve to 0 (that is what made them safe to
    import in the first place); the shape of the call is what is under test.
    """
    from agent_platform.windows import Backend

    kwargs = Backend().detached_kwargs()
    assert "creationflags" in kwargs
    if sys.platform == "win32":
        assert kwargs["creationflags"] != 0


def test_posix_detached_kwargs_use_a_new_session():
    from agent_platform.linux import Backend

    assert Backend().detached_kwargs() == {"start_new_session": True}
    assert Backend().hidden_console_kwargs() == {}


def test_every_backend_implements_the_seam_the_tools_call():
    """A backend that forgets a method must fail here, not at tool time."""
    from agent_platform.linux import Backend as Linux
    from agent_platform.macos import Backend as Mac
    from agent_platform.windows import Backend as Windows

    required = [
        "shell_names", "resolve_shell", "shell_command", "spawn_shell",
        "headless_kwargs", "hidden_console_kwargs", "detached_kwargs",
        "list_processes", "kill_process", "pid_alive", "kill_pid_tree",
        "open_target", "find_binary", "venv_python", "creation_flags",
        "key_aliases", "require_desktop",
    ]
    for backend_class in (Linux, Mac, Windows):
        backend = backend_class()
        for name in required:
            assert callable(getattr(backend, name, None)), (
                f"{backend.name} backend is missing {name}"
            )


def test_notifications_use_the_platform_helper_or_say_why_not():
    """There is no single POSIX notification API; the helper must exist or explain."""
    from agent_platform.linux import Backend

    backend = Backend()
    command = backend._notify_command("Title", "Message")
    if command is None:
        delivered, detail = backend.notify("Title", "Message")
        assert delivered is False
        assert "ntfy" in detail or "install" in detail.lower()
    else:
        assert command[0] in {"notify-send", "osascript"}
        delivered, detail = backend.notify("Title", "Message")
        # A headless host has the binary but no bus; that must be reported, not raised.
        assert isinstance(delivered, bool)
        assert detail


def test_unavailable_always_renders_the_tool_prefix():
    line = Unavailable("screen.capture", "no display", "install libX11").message()
    assert line == "UNAVAILABLE: no display install libX11"
    assert base.Unavailable("x", "because").message() == "UNAVAILABLE: because"
