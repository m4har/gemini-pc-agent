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
import sys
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

    # Which command copies text *out* of a clipboard, in preference order.
    _CLIP_READERS: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("xclip", ("-selection", "clipboard", "-o")),
        ("xsel", ("--clipboard", "--output")),
        ("wl-paste", ("--no-newline",)),
    )
    # Which command puts text *in*, in preference order. Both tools read the
    # text from stdin; wl-copy takes it as an argument on some versions and
    # from stdin on all of them, so stdin is the only safe assumption.
    _CLIP_WRITERS: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("xclip", ("-selection", "clipboard", "-i")),
        ("xsel", ("--clipboard", "--input")),
        ("wl-copy", ()),
    )

    def _clipboard_reader(self) -> tuple[str, list[str]] | None:
        for name, argv in self._CLIP_READERS:
            found = shutil.which(name)
            if found:
                return found, list(argv)
        return None

    def _clipboard_writer(self) -> tuple[str, list[str]] | None:
        for name, argv in self._CLIP_WRITERS:
            found = shutil.which(name)
            if found:
                return found, list(argv)
        return None

    def clipboard_get(self) -> Any:
        """Current clipboard text via xclip/xsel/wl-paste, or Unavailable.

        These tools differ in how they treat a non-text selection: xclip
        exits non-zero with "target not available", which is honest and is
        reported as such.
        """
        reader = self._clipboard_reader()
        if reader is None:
            return self._clipboard_get_via_tk()
        binary, argv = reader
        try:
            proc = subprocess.run(
                [binary, *argv],
                capture_output=True,
                timeout=10,
                **self.headless_kwargs(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return Unavailable("clipboard.get", f"clipboard read failed: {exc}")
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", "replace").strip()
            return Unavailable(
                "clipboard.get",
                f"clipboard read failed: {detail or f'exit {proc.returncode}'}",
            )
        return proc.stdout.decode("utf-8", "replace")

    def clipboard_set(self, text: str) -> Any:
        """Replace the clipboard text, keeping an owner alive afterwards.

        `xclip` and `xsel` fork an owner themselves; when neither is present
        this spawns `agent_platform._clipowner`, because X11 gives the
        selection to a *window* and a process that exits takes it with it.
        """
        writer = self._clipboard_writer()
        if writer is not None:
            binary, argv = writer
            try:
                proc = subprocess.run(
                    [binary, *argv],
                    input=text.encode("utf-8"),
                    capture_output=True,
                    timeout=10,
                    **self.headless_kwargs(),
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return Unavailable("clipboard.set", f"clipboard write failed: {exc}")
            if proc.returncode != 0:
                detail = proc.stderr.decode("utf-8", "replace").strip()
                return Unavailable(
                    "clipboard.set",
                    f"clipboard write failed: {detail or f'exit {proc.returncode}'}",
                )
            return None
        return self._clipboard_set_via_owner(text)

    def _clipboard_get_via_tk(self) -> Any:
        """Read the selection through Tk when no CLI reader exists.

        X11 hands the selection to whichever window owns it, and Tk can ask
        for it directly. That makes reads work on a bare X server where
        `xclip` is not installed — which is the common case on a fresh
        machine, not an exotic one.
        """
        try:
            import tkinter
        except ImportError:
            return self._unavailable_with_remediation(
                "clipboard.get",
                "No clipboard tool is installed and tkinter is missing, "
                "so the selection cannot be read.",
                self._clipboard_hint(),
            )
        try:
            root = tkinter.Tk()
        except tkinter.TclError as exc:
            return Unavailable("clipboard.get", f"cannot open a display: {exc}")
        try:
            root.withdraw()
            return str(root.clipboard_get())
        except tkinter.TclError as exc:
            # An empty or non-text selection raises; it is not a crash.
            return Unavailable("clipboard.get", f"the selection holds no text: {exc}")
        finally:
            try:
                root.destroy()
            except tkinter.TclError:
                pass

    def _clipboard_set_via_owner(self, text: str) -> Any:
        """Hold the selection with a detached helper when no CLI tool exists."""
        try:
            import tkinter  # noqa: F401  (availability probe only)
        except ImportError:
            return self._unavailable_with_remediation(
                "clipboard.set",
                "No clipboard tool is installed and tkinter is missing, "
                "so the selection cannot be owned.",
                self._clipboard_hint(),
            )
        try:
            subprocess.Popen(
                [sys.executable, "-m", "agent_platform._clipowner", text],
                cwd=str(Path(__file__).resolve().parent.parent),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **self.detached_kwargs(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return Unavailable("clipboard.set", f"clipboard helper failed to start: {exc}")
        # The helper needs a moment to take ownership before a reader asks.
        time.sleep(0.3)
        return None

    def _clipboard_hint(self) -> str:
        if self.name == "macos":
            return "pbcopy/pbpaste ship with macOS; this host has neither on PATH."
        return (
            "Install xclip (Debian/Ubuntu: apt install xclip) or "
            "xsel (Fedora: dnf install xsel), or wl-clipboard on Wayland."
        )

    def clipboard_image(self) -> Any:
        """Clipboard images need an image-aware tool; none is assumed here."""
        return self._unavailable_with_remediation(
            "clipboard.image",
            "Reading an image off the clipboard needs xclip with a target "
            "negotiation that this host does not have configured.",
            "Use take_screenshot and read the file instead.",
        )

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
        """Battery level from sysfs (Linux) or `pmset` (macOS).

        A desktop with no battery is not an error: it answers with `present:
        False` so the tool can say "no battery" instead of failing.
        """
        if self.name == "macos":
            return self._battery_macos()
        return self._battery_sysfs()

    def _battery_sysfs(self) -> Any:
        from pathlib import Path as _Path

        base = _Path("/sys/class/power_supply")
        if not base.is_dir():
            return {"present": False, "reason": "this host has no power supply entries"}
        for entry in sorted(base.iterdir()):
            try:
                kind = (entry / "type").read_text().strip().lower()
            except OSError:
                continue
            if kind != "battery":
                continue
            try:
                capacity = int((entry / "capacity").read_text().strip())
            except (OSError, ValueError):
                continue
            status = "unknown"
            try:
                status = (entry / "status").read_text().strip().lower()
            except OSError:
                pass
            plugged: bool | None = None
            for supply in sorted(base.iterdir()):
                try:
                    if (supply / "type").read_text().strip().lower() != "mains":
                        continue
                    plugged = (supply / "online").read_text().strip() == "1"
                    break
                except OSError:
                    continue
            return {
                "present": True,
                "percent": capacity,
                "plugged_in": plugged,
                "state": status,
                "source": f"sysfs:{entry.name}",
            }
        return {"present": False, "reason": "no battery reported by sysfs"}

    def _battery_macos(self) -> Any:
        pmset = shutil.which("pmset")
        if not pmset:
            return {"present": False, "reason": "pmset is not on PATH"}
        try:
            proc = subprocess.run(
                [pmset, "-g", "batt"],
                capture_output=True,
                text=True,
                timeout=10,
                **self.headless_kwargs(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return Unavailable("power.battery", f"pmset failed: {exc}")
        text = proc.stdout or ""
        percent = None
        for token in text.replace(";", " ").split():
            if token.endswith("%"):
                try:
                    percent = int(token.rstrip("%"))
                    break
                except ValueError:
                    continue
        if percent is None:
            return {"present": False, "reason": "pmset reported no battery"}
        return {
            "present": True,
            "percent": percent,
            "plugged_in": "AC Power" in text,
            "state": "charging" if "charging" in text else "discharging",
            "source": "pmset",
        }

    def prevent_sleep(self, enabled: bool, keep_display_on: bool) -> Any:
        """Hold a sleep inhibitor, or release the one this process holds.

        `systemd-inhibit` and `caffeinate` are both one-shot wrappers that keep
        sleeping only while *they* run, so the inhibitor is a child process we
        keep the handle to rather than a system-wide toggle.
        """
        if enabled:
            return self._acquire_sleep_inhibitor(keep_display_on)
        return self._release_sleep_inhibitor()

    def _acquire_sleep_inhibitor(self, keep_display_on: bool) -> Any:
        existing = getattr(self, "_inhibitor", None)
        if existing is not None and existing.poll() is None:
            return f"sleep already inhibited (pid={existing.pid})"

        if self.name == "macos":
            caffeinate = shutil.which("caffeinate")
            if not caffeinate:
                return self._unavailable_with_remediation(
                    "power.prevent_sleep",
                    "caffeinate is not on PATH.",
                    "caffeinate ships with macOS; check PATH.",
                )
            argv = [caffeinate, "-d"]
            if keep_display_on:
                argv.append("-u")
            argv.extend(["sleep", "86400"])
        else:
            inhibitor = shutil.which("systemd-inhibit")
            if inhibitor is None:
                return self._unavailable_with_remediation(
                    "power.prevent_sleep",
                    "systemd-inhibit is not installed, so nothing can hold a sleep lock.",
                    "Install systemd (most distributions ship it) or use "
                    "`caffeinate`-style tooling.",
                )
            argv = [
                inhibitor,
                "--what=idle:sleep",
                "--who=gemini-pc-agent",
                "--why=the agent is running a task",
                "sleep",
                "86400",
            ]
            if keep_display_on:
                argv[1] = "--what=idle:sleep:handle-lid-switch"
        try:
            proc = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **self.detached_kwargs(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return Unavailable("power.prevent_sleep", f"could not start the inhibitor: {exc}")
        self._inhibitor = proc
        display_note = ", display kept on" if keep_display_on else ""
        return f"sleep inhibited via {argv[0]} (pid={proc.pid}{display_note})"

    def _release_sleep_inhibitor(self) -> Any:
        proc = getattr(self, "_inhibitor", None)
        if proc is None or proc.poll() is not None:
            self._inhibitor = None
            return "no sleep inhibitor was held by this process"
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        self._inhibitor = None
        return "sleep inhibitor released"

    def set_volume(self, action: str, steps: int) -> Any:
        """Volume through whichever mixer the host actually has."""
        command = self._volume_command(action, steps)
        if command is None:
            return self._unavailable_with_remediation(
                "power.volume",
                "No mixer command is available (looked for pactl, wpctl, amixer, osascript).",
                "Install PulseAudio/PipeWire (pactl), WirePlumber (wpctl), "
                "or ALSA (amixer).",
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
            return Unavailable("power.volume", f"volume command failed: {exc}")
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
            return Unavailable("power.volume", f"volume command failed: {detail}")
        return f"{action} applied via {command[0]}"

    def _volume_command(self, action: str, steps: int) -> list[str] | None:
        """argv for a volume action, in the order the host would prefer."""
        step = max(1, min(int(steps), 50))
        if self.name == "macos":
            osascript = shutil.which("osascript")
            if not osascript:
                return None
            if action in ("up", "down"):
                delta = step if action == "up" else -step
                return [
                    osascript,
                    "-e",
                    f"set volume output volume ((output volume of (get volume settings)) + {delta})",
                ]
            if action == "mute":
                return [osascript, "-e", "set volume output muted true"]
            if action == "unmute":
                return [osascript, "-e", "set volume output muted false"]
            return None

        pactl = shutil.which("pactl")
        wpctl = shutil.which("wpctl")
        amixer = shutil.which("amixer")
        if pactl:
            if action in ("up", "down"):
                sign = "+" if action == "up" else "-"
                return [pactl, "set-sink-volume", "@DEFAULT_SINK@", f"{sign}{step}%"]
            if action == "mute":
                return [pactl, "set-sink-mute", "@DEFAULT_SINK@", "1"]
            if action == "unmute":
                return [pactl, "set-sink-mute", "@DEFAULT_SINK@", "0"]
        if wpctl:
            if action in ("up", "down"):
                # wpctl spells a relative change as `5%+` / `5%-`, not `+0.05`.
                sign = "+" if action == "up" else "-"
                return [wpctl, "set-volume", "@DEFAULT_AUDIO_SINK@", f"{step}%{sign}"]
            if action == "mute":
                return [wpctl, "set-mute", "@DEFAULT_AUDIO_SINK@", "1"]
            if action == "unmute":
                return [wpctl, "set-mute", "@DEFAULT_AUDIO_SINK@", "0"]
        if amixer:
            if action in ("up", "down"):
                sign = "+" if action == "up" else "-"
                return [amixer, "-q", "sset", "Master", f"{step}%{sign}"]
            if action == "mute":
                return [amixer, "-q", "sset", "Master", "mute"]
            if action == "unmute":
                return [amixer, "-q", "sset", "Master", "unmute"]
        return None

    def lock_screen(self) -> Any:
        """Lock via the session's own locker, refusing to guess."""
        failures: list[str] = []
        for binary, argv in self._locker_candidates():
            found = shutil.which(binary)
            if not found:
                continue
            try:
                proc = subprocess.run(
                    [found, *argv],
                    capture_output=True,
                    text=True,
                    timeout=15,
                    **self.headless_kwargs(),
                )
            except (OSError, subprocess.SubprocessError) as exc:
                failures.append(f"{binary}: {exc}")
                continue
            if proc.returncode == 0:
                return f"screen locked via {binary}"
            detail = (proc.stderr or proc.stdout or "").strip()
            failures.append(f"{binary}: {detail or f'exit {proc.returncode}'}")
        if failures:
            return Unavailable(
                "power.lock",
                "No installed screen locker would lock this session: " + "; ".join(failures),
            )
        return self._unavailable_with_remediation(
            "power.lock",
            "No screen locker is installed.",
            "Install one for your desktop: loginctl (systemd), "
            "gnome-screensaver-command, xdg-screensaver, swaylock, or i3lock.",
        )

    def _locker_candidates(self) -> tuple[tuple[str, tuple[str, ...]], ...]:
        if self.name == "macos":
            return (
                ("osascript", ("-e", 'tell application "System Events" to keystroke "q" using {control down, command down}')),
            )
        return (
            ("loginctl", ("lock-session",)),
            ("xdg-screensaver", ("lock",)),
            ("gnome-screensaver-command", ("-l",)),
            ("swaylock", ()),
            ("i3lock", ()),
            ("xscreensaver-command", ("-lock",)),
        )

    # -- autostart ---------------------------------------------------------

    def autostart_path(self) -> Any:
        """Where the autostart entry lives on this host."""
        if self.name == "macos":
            return str(_macos_launch_agent_path())
        return str(_linux_autostart_path())

    def autostart_enabled(self) -> Any:
        path = self.autostart_path()
        if isinstance(path, Unavailable):
            return path
        from pathlib import Path as _Path

        return _Path(path).exists()

    def set_autostart(self, enabled: bool) -> Any:
        """Install or remove the autostart entry, reporting what it wrote."""
        from pathlib import Path as _Path

        path_text = self.autostart_path()
        if isinstance(path_text, Unavailable):
            return path_text
        path = _Path(path_text)
        if not enabled:
            if path.exists():
                try:
                    path.unlink()
                except OSError as exc:
                    return Unavailable("autostart.set", f"could not remove {path}: {exc}")
                return f"autostart removed: {path}"
            return f"autostart was not installed: {path}"
        content = self._autostart_content()
        if isinstance(content, Unavailable):
            return content
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except OSError as exc:
            return Unavailable("autostart.set", f"could not write {path}: {exc}")
        return f"autostart installed: {path}"

    def _autostart_content(self) -> Any:
        """The launcher file body for this host."""
        root = Path(__file__).resolve().parent.parent
        if self.name == "macos":
            return _macos_launch_agent_body(root)
        return _linux_desktop_entry_body(root)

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


def _linux_autostart_path():
    """The freedesktop autostart entry: honours XDG_CONFIG_HOME."""
    from pathlib import Path as _Path

    config_home = os.environ.get("XDG_CONFIG_HOME") or str(_Path.home() / ".config")
    return _Path(config_home) / "autostart" / "gemini-pc-agent.desktop"


def _linux_desktop_entry_body(root) -> str:
    """A `.desktop` entry that runs the POSIX launcher, not a hardcoded python."""
    launcher = root / "start.sh"
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Gemini PC Agent\n"
        "Comment=Control this PC from Gemini Web\n"
        f"Exec={launcher}\n"
        f"Path={root}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def _macos_launch_agent_path():
    """`~/Library/LaunchAgents` is where a per-user agent belongs."""
    from pathlib import Path as _Path

    return _Path.home() / "Library" / "LaunchAgents" / "com.geminipcagent.agent.plist"


def _macos_launch_agent_body(root) -> str:
    """A LaunchAgent plist that runs the POSIX launcher at login."""
    launcher = root / "start.sh"
    log_dir = root / "logs"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        "<dict>\n"
        "  <key>Label</key><string>com.geminipcagent.agent</string>\n"
        "  <key>ProgramArguments</key>\n"
        "  <array>\n"
        f"    <string>{launcher}</string>\n"
        "  </array>\n"
        f"  <key>WorkingDirectory</key><string>{root}</string>\n"
        "  <key>RunAtLoad</key><true/>\n"
        "  <key>KeepAlive</key><false/>\n"
        f"  <key>StandardOutPath</key><string>{log_dir / 'launchd.out.log'}</string>\n"
        f"  <key>StandardErrorPath</key><string>{log_dir / 'launchd.err.log'}</string>\n"
        "</dict>\n"
        "</plist>\n"
    )
