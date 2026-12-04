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
import shlex
import shutil
import signal
import subprocess
import time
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

    def _unavailable_with_remediation(
        self, capability: str, reason: str, remediation: str
    ) -> Unavailable:
        """A missing dependency, with the command that installs it."""
        return Unavailable(capability, reason, remediation)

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
        if shell == "sh":
            return ["/bin/sh", "-c", command]
        return [f"/bin/{shell}", "-lc", command]

    def shell_names(self) -> list[str]:
        """Shells this platform accepts, the default first.

        `zsh` is the macOS default but is filtered out by `resolve_shell` on a
        Linux host that has no `/bin/zsh`.
        """
        if self.name == "macos":
            return ["zsh", "sh", "bash"]
        return ["sh", "bash", "zsh"]

    def _shell_exists(self, shell: str) -> bool:
        """Whether `/bin/<shell>` is on this host."""
        if shell == "sh":
            return Path("/bin/sh").exists()
        return Path(f"/bin/{shell}").exists() or shutil.which(shell) is not None

    def resolve_shell(self, shell: str) -> str | Unavailable:
        """Pick a shell the user asked for, or explain why it is not here."""
        available = self.shell_names()
        wanted = (shell or "").strip().lower()
        if not wanted:
            return available[0]
        if wanted in available and self._shell_exists(wanted):
            return wanted
        installed = [s for s in available if self._shell_exists(s)]
        return Unavailable(
            f"shell.{wanted}",
            f"The {wanted!r} shell is not available on this {self.name} host.",
            f"Shells installed here: {', '.join(installed) or 'none'}.",
        )

    def spawn_shell(self, command: str, shell: str) -> dict[str, Any]:
        """Keyword arguments for `subprocess.run`/`Popen` on this platform.

        Deliberately does not carry `cwd`: the caller owns it.
        """
        return {"start_new_session": True}

    def headless_kwargs(self) -> dict[str, Any]:
        """POSIX needs no special flags to stay invisible."""
        return {}

    def hidden_console_kwargs(self) -> dict[str, Any]:
        """POSIX has no console window to suppress."""
        return {}

    def detached_kwargs(self) -> dict[str, Any]:
        """A new session detaches a POSIX child from its parent's terminal."""
        return {"start_new_session": True}

    def list_processes(self, name_filter: str) -> Any:
        """The tool's process listing, in the same shape `tasklist` produced.

        Windows prints `tasklist`'s CSV rows so a client can parse them. POSIX
        prints one aligned row per process with the same content: image name,
        pid, session, memory. The columns are stable across platforms even
        though the widths are not.
        """
        try:
            import psutil  # type: ignore
        except Exception:
            return self._unavailable_with_remediation(
                "process.list", "psutil is not installed.", "pip install psutil"
            )

        needle = name_filter.lower().strip()
        rows: list[str] = []
        for proc in psutil.process_iter(["pid", "name", "memory_info"]):
            info = proc.info
            name = info.get("name") or ""
            if needle and needle not in name.lower():
                continue
            mem = info.get("memory_info")
            rss_kb = int(getattr(mem, "rss", 0) // 1024) if mem else 0
            rows.append(f'"{name}","{info.get("pid")}","{rss_kb} K"')
            if len(rows) >= 200:
                break

        if not rows:
            return "No matching processes."
        return "\n".join(rows) + f"\n[total shown: {len(rows)}]"

    def kill_process(self, pid: int, force: bool) -> Any:
        """The tool's kill result."""
        sig = signal.SIGKILL if force else signal.SIGTERM
        try:
            os.kill(int(pid), sig)
        except ProcessLookupError:
            return f"exit=128\nNo process with PID {pid}."
        except PermissionError as exc:
            return f"exit=1\nERROR: not permitted to signal PID {pid}: {exc}"
        except OSError as exc:
            return f"exit=1\nERROR: {exc}"
        return f"exit=0\nsent {sig.name} to pid {pid}"

    def kill_pid_tree(self, pid: int) -> None:
        """Best-effort process-tree termination used by the job manager.

        The job is spawned with `start_new_session=True`, so its pgid equals its
        pid and killing the group takes the children with it.
        """
        try:
            os.killpg(os.getpgid(pid), signal.SIGKILL)
        except (OSError, ProcessLookupError):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def pid_alive(self, pid: int) -> bool:
        """Whether a process with this pid still exists."""
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        return True

    def open_target(self, target: str, arguments: str) -> Any:
        """The `open_application` result.

        POSIX has no `os.startfile`; `open` on macOS and `xdg-open` on Linux do
        the same job (shell association, URLs, folders). The spawned process is
        detached so the server never waits on a GUI app.
        """
        opener = "open" if self.name == "macos" else "xdg-open"
        if shutil.which(opener) is None:
            return Unavailable(
                "process.open",
                f"{opener} is not available to open {target!r}.",
                "On Linux install xdg-utils (`sudo apt install xdg-utils` or "
                "`sudo dnf install xdg-utils`).",
            )
        argv = [opener, target]
        if arguments.strip():
            argv.extend(shlex.split(arguments))
        try:
            proc = subprocess.Popen(
                argv,
                shell=False,
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return f"ERROR: failed to open {target!r}: {exc}"
        time.sleep(0.4)
        return f"launched pid={proc.pid}: {target} {arguments}".strip()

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
        """A desktop notification, via `notify-send` or `osascript`.

        There is no single POSIX notification API; this is the best
        command-line equivalent the host can offer.
        """
        command = self._notify_command(title, message)
        if command is None:
            return False, (
                "No notification helper on this host; install libnotify "
                "(`notify-send`) or use channel='ntfy'."
            )
        try:
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=10,
                **self.headless_kwargs(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"notification command failed: {exc}"
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
            return False, detail
        return True, f"notification shown via {command[0]}"

    def _notify_command(self, title: str, message: str) -> list[str] | None:
        """The argv that raises a desktop notification, or None if there is none."""
        if shutil.which("notify-send"):
            return ["notify-send", title, message]
        if shutil.which("osascript"):
            escaped_title = title.replace('"', '\\"')
            escaped_message = message.replace('"', '\\"')
            return [
                "osascript",
                "-e",
                f'display notification "{escaped_message}" with title "{escaped_title}"',
            ]
        return None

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
