"""Test-only fake backend.

Production never imports this module. It exists so a test can run any tool on
any host: every method records the call it received and returns a canned
answer, so a test asserts on what the tool asked the platform to do instead of
on the machine it happens to run on.
"""

from __future__ import annotations

from typing import Any

import agent_platform
from agent_platform._posix import PosixBackend
from agent_platform.base import (
    BatteryState,
    MonitorBounds,
    MousePosition,
    SystemMetrics,
)


class FakeBackend(PosixBackend):
    """Records every call; returns whatever the test configured."""

    name = "fake"

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.responses: dict[str, Any] = {}
        self.windows: list[Any] = []
        self.monitors: list[MonitorBounds] = [
            MonitorBounds(left=0, top=0, right=1920, bottom=1080)
        ]
        self.screen: tuple[int, int] = (1920, 1080)
        self.cursor = MousePosition(x=0, y=0)
        self.clipboard: str = ""
        self.desktop_error: str | None = None

    # -- recording ---------------------------------------------------------

    def _record(self, name: str, **kwargs: Any) -> None:
        self.calls.append((name, kwargs))

    def called(self, name: str) -> list[dict[str, Any]]:
        """Every recorded call to `name`, in order."""
        return [kwargs for call, kwargs in self.calls if call == name]

    def called_once(self, name: str) -> bool:
        return len(self.called(name)) == 1

    # -- overrides ---------------------------------------------------------

    def require_desktop(self) -> None:
        self._record("require_desktop")
        if self.desktop_error:
            raise RuntimeError(self.desktop_error)

    def list_monitors(self):
        self._record("list_monitors")
        return self.responses.get("list_monitors", self.monitors)

    def capture_screen(self, *, window_title="", region="", monitor=None):
        self._record(
            "capture_screen",
            window_title=window_title,
            region=region,
            monitor=monitor,
        )
        if "capture_screen" in self.responses:
            return self.responses["capture_screen"]
        from PIL import Image

        return Image.new("RGB", (100, 100)), (0, 0)

    def screen_size(self):
        self._record("screen_size")
        return self.responses.get("screen_size", self.screen)

    def cursor_position(self):
        self._record("cursor_position")
        return self.responses.get("cursor_position", self.cursor)

    def cursor_on_screen(self, x, y):
        self._record("cursor_on_screen", x=x, y=y)
        return self.responses.get("cursor_on_screen", True)

    def mouse_move(self, x, y, duration):
        self._record("mouse_move", x=x, y=y, duration=duration)
        return f"cursor now at {x},{y} (screen 1920x1080)"

    def mouse_click(self, x, y, click):
        self._record("mouse_click", x=x, y=y, click=click)
        return f"clicked {click.button} at {x},{y}"

    def mouse_drag(self, drag):
        self._record("mouse_drag", drag=drag)
        return f"dragged ({drag.start_x},{drag.start_y}) -> ({drag.end_x},{drag.end_y})"

    def mouse_scroll(self, clicks, x, y):
        self._record("mouse_scroll", clicks=clicks, x=x, y=y)
        return f"scrolled {clicks} clicks"

    def type_text(self, text, use_clipboard, press_enter):
        self._record("type_text", text=text, use_clipboard=use_clipboard, press_enter=press_enter)
        return f"typed {len(text)} characters" + (" + enter" if press_enter else "")

    def press_key(self, key):
        self._record("press_key", key=key)
        return f"pressed key: {key}"

    def list_windows(self):
        self._record("list_windows")
        return self.responses.get("list_windows", self.windows)

    def find_window(self, title_filter):
        self._record("find_window", title_filter=title_filter)
        needle = title_filter.lower().strip()
        for win in self.windows:
            if win.title and needle in win.title.lower():
                return win
        return None

    def window_handle(self, win):
        return str(getattr(win, "handle", "")) or f"0x{win._hWnd:08X}"

    def clipboard_get(self):
        self._record("clipboard_get")
        return self.responses.get("clipboard_get", self.clipboard)

    def clipboard_set(self, text):
        self._record("clipboard_set", text=text)
        if "clipboard_set" in self.responses:
            return self.responses["clipboard_set"]
        self.clipboard = text
        return None

    def clipboard_image(self):
        self._record("clipboard_image")
        return self.responses.get("clipboard_image", agent_platform.Unavailable("clipboard.image", "no image"))

    def shell_command(self, command, shell):
        self._record("shell_command", command=command, shell=shell)
        return self.responses.get("shell_command", ["/bin/sh", "-lc", command])

    def spawn_shell(self, command, shell):
        self._record("spawn_shell", command=command, shell=shell)
        return {"cwd": None, "start_new_session": True}

    def shell_names(self):
        self._record("shell_names")
        return self.responses.get("shell_names", ["sh", "bash", "zsh"])

    def _shell_exists(self, shell):
        return True

    def headless_kwargs(self):
        self._record("headless_kwargs")
        return self.responses.get("headless_kwargs", {})

    def pid_alive(self, pid):
        self._record("pid_alive", pid=pid)
        return self.responses.get("pid_alive", False)

    def list_processes(self, name_filter):
        self._record("list_processes", name_filter=name_filter)
        return self.responses.get("list_processes", "No matching processes.")

    def kill_process(self, pid, force):
        self._record("kill_process", pid=pid, force=force)
        return self.responses.get("kill_process", f"exit=0\nSUCCESS: pid {pid}")

    def kill_pid_tree(self, pid):
        self._record("kill_pid_tree", pid=pid)

    def open_target(self, target, arguments):
        self._record("open_target", target=target, arguments=arguments)
        return self.responses.get("open_target", f"launched: {target}")

    def metrics(self):
        self._record("metrics")
        return self.responses.get(
            "metrics",
            SystemMetrics(
                ram_total_gb=16.0,
                ram_free_gb=8.0,
                ram_used_pct=50,
                cpu_pct=12.5,
                cpu_pct_display=12.5,
                process_count=100,
            ),
        )

    def cpu_percent(self):
        self._record("cpu_percent")
        return float(self.responses.get("cpu_percent", 12.5))

    def disk_roots(self):
        self._record("disk_roots")
        return self.responses.get("disk_roots", ["/"])

    def disk_usage(self, root):
        self._record("disk_usage", root=root)
        return self.responses.get("disk_usage", (500.0, 250.0, 50.0))

    def session_user(self):
        self._record("session_user")
        return self.responses.get("session_user", "tester")

    def session_name(self):
        self._record("session_name")
        return self.responses.get("session_name", "tty")

    def battery_state(self):
        self._record("battery_state")
        return self.responses.get(
            "battery_state",
            BatteryState(power="AC Power (plugged in)", percent="80%", remaining="120 min", saver="OFF"),
        )

    def prevent_sleep(self, enabled, keep_display_on):
        self._record("prevent_sleep", enabled=enabled, keep_display_on=keep_display_on)
        return self.responses.get("prevent_sleep", "OK: sleep prevention ENABLED (keep_display_on=False)")

    def set_volume(self, action, steps):
        self._record("set_volume", action=action, steps=steps)
        return self.responses.get("set_volume", f"OK: volume {action}")

    def lock_screen(self):
        self._record("lock_screen")
        return self.responses.get("lock_screen", "OK: screen locked")

    def autostart_path(self):
        self._record("autostart_path")
        return self.responses.get("autostart_path", "/tmp/fake-autostart")

    def autostart_enabled(self):
        self._record("autostart_enabled")
        return self.responses.get("autostart_enabled", False)

    def set_autostart(self, enabled):
        self._record("set_autostart", enabled=enabled)
        return self.responses.get("set_autostart", {"ok": True})

    def notify(self, title, message):
        self._record("notify", title=title, message=message)
        return self.responses.get("notify", (True, "notification sent"))

    def find_binary(self, name):
        self._record("find_binary", name=name)
        return self.responses.get("find_binary", f"/usr/bin/{name}")

    def creation_flags(self, *, new_group=False, detached=False):
        self._record("creation_flags", new_group=new_group, detached=detached)
        return 0

    def ignore_console_signals(self):
        self._record("ignore_console_signals")

    def venv_python(self):
        self._record("venv_python")
        return self.responses.get("venv_python", "/usr/bin/python3")
