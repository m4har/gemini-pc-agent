"""Shared POSIX behaviour, and the stub every unimplemented method falls back to.

The POSIX backends differ in how they talk to the desktop, but they agree on
the parts that are not a desktop at all: the shell, the interpreter path, and
signal handling. Those live here so `macos.py` and `linux.py` only carry what
is genuinely Mac- or Linux-specific.

Until tickets T3-T13 fill in a capability, its methods return
`Unavailable` naming what is missing. Nothing here raises for absence.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

from .base import Unavailable


class PosixBackend:
    """What macOS and Linux agree on, plus the unavailable stub for the rest."""

    name = "posix"

    def _unavailable(self, capability: str) -> Unavailable:
        """The stub result for a capability this backend has not implemented."""
        return Unavailable(
            capability,
            f"{capability} is not implemented on {self.name} yet.",
        )

    # -- desktop session ---------------------------------------------------

    def require_desktop(self) -> None:
        """Raise `RuntimeError` unless this process owns a usable desktop."""
        raise RuntimeError(
            f"No interactive desktop available for GUI control on {self.name} yet."
        )

    # -- screenshot --------------------------------------------------------

    def list_monitors(self) -> Sequence[Any] | Unavailable:
        return self._unavailable("screen.monitors")

    def capture_screen(
        self, *, window_title: str = "", region: str = "", monitor: int | None = None
    ) -> Any:
        return self._unavailable("screen.capture")

    def screen_size(self) -> Any:
        return self._unavailable("screen.size")

    def cursor_position(self) -> Any:
        return self._unavailable("screen.cursor")

    def cursor_on_screen(self, x: int, y: int) -> Any:
        return self._unavailable("screen.on_screen")

    # -- mouse -------------------------------------------------------------

    def mouse_move(self, x: int, y: int, duration: float) -> Any:
        return self._unavailable("mouse.move")

    def mouse_click(self, x: int | None, y: int | None, click: Any) -> Any:
        return self._unavailable("mouse.click")

    def mouse_drag(self, drag: Any) -> Any:
        return self._unavailable("mouse.drag")

    def mouse_scroll(self, clicks: int, x: int | None, y: int | None) -> Any:
        return self._unavailable("mouse.scroll")

    # -- keyboard ----------------------------------------------------------

    def type_text(self, text: str, use_clipboard: bool, press_enter: bool) -> Any:
        return self._unavailable("keyboard.type")

    def press_key(self, key: str) -> Any:
        return self._unavailable("keyboard.press")

    def key_aliases(self) -> dict[str, str]:
        """POSIX hotkeys use cmd where Windows uses ctrl."""
        return {
            "enter": "enter",
            "return": "enter",
            "esc": "escape",
            "escape": "escape",
            "tab": "tab",
            "space": "space",
            "backspace": "backspace",
            "delete": "delete",
            "del": "delete",
            "insert": "insert",
            "home": "home",
            "end": "end",
            "pageup": "pageup",
            "pagedown": "pagedown",
            "up": "up",
            "down": "down",
            "left": "left",
            "right": "right",
            "win": "command",
            "cmd": "command",
            "ctrl": "ctrl",
            "control": "ctrl",
            "alt": "alt",
            "shift": "shift",
        }

    # -- windows -----------------------------------------------------------

    def list_windows(self) -> Any:
        return self._unavailable("window.list")

    def find_window(self, title_filter: str) -> Any | None:
        return None

    def window_handle(self, win: Any) -> str:
        return str(getattr(win, "handle", ""))

    # -- clipboard ---------------------------------------------------------

    def clipboard_get(self) -> Any:
        return self._unavailable("clipboard.get")

    def clipboard_set(self, text: str) -> Any:
        return self._unavailable("clipboard.set")

    def clipboard_image(self) -> Any:
        return self._unavailable("clipboard.image")

    # -- shell / processes -------------------------------------------------

    def shell_command(self, command: str, shell: str) -> list[str]:
        """POSIX shells always run login-shell, so PATH comes from the profile.

        A process started by launchd inherits only
        `/usr/bin:/bin:/usr/sbin:/sbin`, so a non-login shell cannot find the
        tools the user installed with Homebrew.
        """
        return ["/bin/zsh" if self.name == "macos" else "/bin/sh", "-lc", command]

    def spawn_shell(self, command: str, shell: str) -> dict[str, Any]:
        return {"cwd": None, "start_new_session": True}

    def list_processes(self, name_filter: str) -> Any:
        return self._unavailable("process.list")

    def kill_process(self, pid: int, force: bool) -> Any:
        return self._unavailable("process.kill")

    def kill_pid_tree(self, pid: int) -> None:
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def open_target(self, target: str, arguments: str) -> Any:
        return self._unavailable("process.open")

    # -- metrics -----------------------------------------------------------

    def metrics(self) -> Any:
        return self._unavailable("system.metrics")

    def cpu_percent(self) -> float:
        try:
            import psutil  # type: ignore

            return float(psutil.cpu_percent(interval=0.2))
        except Exception:
            return 0.0

    def disk_roots(self) -> Sequence[str]:
        return ["/"]

    def disk_usage(self, root: str) -> tuple[float, float, float]:
        disk = shutil.disk_usage(root)
        used_pct = (disk.used / disk.total * 100) if disk.total else 0.0
        return disk.total / 1024**3, disk.free / 1024**3, used_pct

    def session_user(self) -> str:
        return os.environ.get("USER", "?")

    def session_name(self) -> str:
        return os.environ.get("XDG_SESSION_TYPE", "none")

    # -- power -------------------------------------------------------------

    def battery_state(self) -> Any:
        return self._unavailable("power.battery")

    def prevent_sleep(self, enabled: bool, keep_display_on: bool) -> Any:
        return self._unavailable("power.prevent_sleep")

    def set_volume(self, action: str, steps: int) -> Any:
        return self._unavailable("power.volume")

    def lock_screen(self) -> Any:
        return self._unavailable("power.lock")

    # -- autostart ---------------------------------------------------------

    def autostart_path(self) -> Any:
        return self._unavailable("autostart.path")

    def autostart_enabled(self) -> Any:
        return self._unavailable("autostart.enabled")

    def set_autostart(self, enabled: bool) -> Any:
        return self._unavailable("autostart.set")

    # -- notification ------------------------------------------------------

    def notify(self, title: str, message: str) -> tuple[bool, str]:
        return False, f"notifications are not implemented on {self.name} yet"

    # -- binaries ----------------------------------------------------------

    def find_binary(self, name: str) -> str | None:
        return shutil.which(name)

    # -- platform glue -----------------------------------------------------

    def creation_flags(self, *, new_group: bool = False, detached: bool = False) -> int:
        """POSIX expresses detachment through `start_new_session`, not flags."""
        return 0

    def ignore_console_signals(self) -> None:
        """POSIX has no console control events; the watchdog uses setsid."""
        for name in ("SIGHUP", "SIGINT", "SIGTERM"):
            sig = getattr(signal, name, None)
            if sig is None:
                continue
            try:
                signal.signal(sig, signal.SIG_IGN)
            except (OSError, ValueError):
                pass

    def venv_python(self) -> str:
        base = Path(__file__).resolve().parent.parent
        return str(base / ".venv" / "bin" / "python")
