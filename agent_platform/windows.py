"""Windows backend: the pre-existing Win32 code, moved behind the seam.

Every body here was copied out of `server.py`, `tools/power_sys.py`,
`tools/productivity.py`, `tools/window_ext.py`, `tools/uia.py`, `admin.py` or
`watchdog.py`. The return strings are the originals: Windows behaviour must
not change, and this module is the whole of that promise.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Sequence

import gui_libs

from .base import (
    BatteryState,
    MonitorBounds,
    MouseClick,
    MouseDrag,
    MousePosition,
    SystemMetrics,
    Unavailable,
)

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
KEYEVENTF_KEYUP = 0x0002


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


class _MemStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


KEY_ALIASES = {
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
    "win": "win",
    "cmd": "command",
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
}


class Backend:
    """Win32 implementation. Moved from the modules listed in the docstring."""

    name = "windows"

    # -- desktop session ---------------------------------------------------

    def require_desktop(self) -> None:
        """Refuse GUI control unless this process owns an interactive desktop.

        SESSIONNAME is not always exported into the environment, so on Windows
        we ask Windows directly: the current process must sit in the same
        session as the console (the session that owns the visible desktop).
        """
        k32 = ctypes.windll.kernel32
        session_id = ctypes.wintypes.DWORD()
        if not k32.ProcessIdToSessionId(
            ctypes.wintypes.DWORD(os.getpid()), ctypes.byref(session_id)
        ):
            raise RuntimeError(
                "Could not determine the Windows session id for this process."
            )

        try:
            import win32ts  # type: ignore

            console_session = win32ts.WTSGetActiveConsoleSessionId()
        except Exception:
            console_session = None

        if console_session and console_session != session_id.value:
            raise RuntimeError(
                f"This MCP server runs in Windows session {session_id.value} but the active "
                f"console session is {console_session}. GUI control needs the server to run "
                f"inside the logged-in desktop session."
            )

        # Final proof: can we actually capture the screen?
        try:
            gui_libs.pyautogui().screenshot()
        except Exception as exc:
            raise RuntimeError(
                f"No interactive desktop available for GUI control: {exc}. "
                f"Start the server from a logged-in Windows session."
            ) from exc

    # -- screenshot --------------------------------------------------------

    def list_monitors(self) -> Sequence[MonitorBounds] | Unavailable:
        """All connected monitors, in screen coordinates."""
        from ctypes import wintypes

        monitors: list[MonitorBounds] = []

        class _RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        cb_type = ctypes.WINFUNCTYPE(
            ctypes.c_int,
            wintypes.HMONITOR,
            wintypes.HDC,
            ctypes.POINTER(_RECT),
            wintypes.LPARAM,
        )

        def _cb(_hmon, _hdc, lprect, _lparam):
            r = lprect.contents
            monitors.append(
                MonitorBounds(left=r.left, top=r.top, right=r.right, bottom=r.bottom)
            )
            return 1

        ctypes.windll.user32.EnumDisplayMonitors(0, 0, cb_type(_cb), 0)
        return monitors

    def capture_screen(
        self,
        *,
        window_title: str = "",
        region: str = "",
        monitor: int | None = None,
    ) -> Any:
        """Capture a PIL image plus the screen-coordinate origin of the crop."""
        from PIL import ImageGrab

        origin_x, origin_y = 0, 0

        if window_title.strip():
            needle = window_title.strip().lower()
            target_win = next(
                (
                    w
                    for w in gui_libs.pygetwindow().getAllWindows()
                    if w.title and needle in w.title.lower()
                ),
                None,
            )
            if not target_win:
                raise ValueError(f"No window matching {window_title!r}")
            bbox = (
                target_win.left,
                target_win.top,
                target_win.left + target_win.width,
                target_win.top + target_win.height,
            )
            origin_x, origin_y = target_win.left, target_win.top
            img = ImageGrab.grab(bbox=bbox, all_screens=True)
        elif region.strip():
            parts = [int(p.strip()) for p in region.split(",")]
            if len(parts) != 4:
                raise ValueError("region must be 'x,y,w,h'")
            rx, ry, rw, rh = parts
            origin_x, origin_y = rx, ry
            img = ImageGrab.grab(bbox=(rx, ry, rx + rw, ry + rh), all_screens=True)
        elif monitor is not None:
            if monitor == 0:
                img = ImageGrab.grab(all_screens=True)
            else:
                mons = self.list_monitors()
                idx = int(monitor) - 1
                if idx < 0 or idx >= len(mons):
                    raise ValueError(
                        f"Monitor {monitor} not found (available: 1..{len(mons)})"
                    )
                bbox = (
                    mons[idx].left,
                    mons[idx].top,
                    mons[idx].right,
                    mons[idx].bottom,
                )
                origin_x, origin_y = bbox[0], bbox[1]
                img = ImageGrab.grab(bbox=bbox, all_screens=True)
        else:
            img = gui_libs.pyautogui().screenshot()

        return img, (origin_x, origin_y)

    def screen_size(self) -> tuple[int, int] | Unavailable:
        """Primary screen size in the coordinate space mouse calls use."""
        try:
            return gui_libs.pyautogui().size()
        except RuntimeError as exc:
            return Unavailable("screen.size", str(exc))

    def cursor_position(self) -> MousePosition | Unavailable:
        """Current cursor position in the same space as `screen_size`."""
        try:
            x, y = gui_libs.pyautogui().position()
        except RuntimeError as exc:
            return Unavailable("screen.cursor", str(exc))
        return MousePosition(x=int(x), y=int(y))

    def cursor_on_screen(self, x: int, y: int) -> bool | Unavailable:
        """Whether a coordinate lies on a screen."""
        try:
            return bool(gui_libs.pyautogui().onScreen(x, y))
        except RuntimeError as exc:
            return Unavailable("screen.on_screen", str(exc))
    # -- mouse -------------------------------------------------------------

    def mouse_move(self, x: int, y: int, duration: float) -> str:
        """Move the cursor and return the tool's success line."""
        pg = gui_libs.pyautogui()
        w, h = pg.size()
        x = max(0, min(int(x), w - 1))
        y = max(0, min(int(y), h - 1))
        pg.moveTo(x, y, duration=max(0.0, float(duration)))
        return f"cursor now at {x},{y} (screen {w}x{h})"

    def mouse_click(self, x: int | None, y: int | None, click: MouseClick) -> str:
        """Click, optionally moving first, and return the tool's line."""
        pg = gui_libs.pyautogui()
        if x is not None and y is not None:
            pg.moveTo(int(x), int(y), duration=0.15)
        pg.click(
            button=click.button,
            clicks=int(click.clicks),
            double=bool(click.double),
            interval=0.08,
        )
        pos = pg.position()
        return f"clicked {click.button} at {pos[0]},{pos[1]}"

    def mouse_drag(self, drag: MouseDrag) -> str:
        """Press, drag and release; return the tool's line."""
        pg = gui_libs.pyautogui()
        pg.moveTo(int(drag.start_x), int(drag.start_y), duration=0.15)
        pg.dragTo(
            int(drag.end_x),
            int(drag.end_y),
            duration=max(0.1, float(drag.duration)),
            button=drag.button,
        )
        return f"dragged ({drag.start_x},{drag.start_y}) -> ({drag.end_x},{drag.end_y})"

    def mouse_scroll(self, clicks: int, x: int | None, y: int | None) -> str:
        """Scroll the wheel; return the tool's line."""
        pg = gui_libs.pyautogui()
        if x is not None and y is not None:
            pg.moveTo(int(x), int(y), duration=0.1)
        pg.scroll(int(clicks))
        return f"scrolled {clicks} clicks"

    # -- keyboard ----------------------------------------------------------

    def type_text(
        self, text: str, use_clipboard: bool, press_enter: bool
    ) -> str | Unavailable:
        """Type into the focused window; return the tool's line."""
        import pyperclip

        pg = gui_libs.pyautogui()
        if use_clipboard:
            previous = None
            try:
                previous = pyperclip.paste()
            except Exception:
                previous = None
            pyperclip.copy(text)
            pg.hotkey("ctrl", "v")
            time.sleep(0.25)
            if previous is not None:
                try:
                    pyperclip.copy(previous)
                except Exception:
                    pass
        else:
            pg.typewrite(text, interval=0.01)
        if press_enter:
            pg.press("enter")
        return f"typed {len(text)} characters" + (" + enter" if press_enter else "")

    def press_key(self, key: str) -> str | Unavailable:
        """Press a key or combination; return the tool's line."""
        pg = gui_libs.pyautogui()
        raw = key.strip()
        if "+" in raw:
            parts = [p.strip().lower() for p in raw.split("+") if p.strip()]
            mapped = [KEY_ALIASES.get(p, p) for p in parts]
            pg.hotkey(*mapped)
            return f"pressed hotkey: {raw} -> {mapped}"
        single = KEY_ALIASES.get(raw.lower(), raw.lower())
        pg.press(single)
        return f"pressed key: {raw} -> {single}"

    def key_aliases(self) -> dict[str, str]:
        """Tool-facing key names mapped to this platform's key names."""
        return dict(KEY_ALIASES)
    # -- windows -----------------------------------------------------------

    def list_windows(self) -> Sequence[Any] | Unavailable:
        """Raw window records for the tool layer to filter and render."""
        try:
            return list(gui_libs.pygetwindow().getAllWindows())
        except RuntimeError as exc:
            return Unavailable("window.list", str(exc))

    def find_window(self, title_filter: str) -> Any | None:
        """First window whose title contains `title_filter`, or None."""
        needle = title_filter.lower().strip()
        for win in gui_libs.pygetwindow().getAllWindows():
            if win.title and needle in win.title.lower():
                return win
        return None

    def window_handle(self, win: Any) -> str:
        """The handle text `list_windows` prints, byte-identical to the original."""
        return f"0x{win._hWnd:08X}"

    def window_geometry_of(self, win: Any) -> Any:
        """pygetwindow's own rectangle, unchanged from before the seam."""
        from .base import WindowGeometry

        try:
            return WindowGeometry(
                x=int(win.left), y=int(win.top), width=int(win.width), height=int(win.height)
            )
        except (AttributeError, TypeError, ValueError) as exc:
            return Unavailable("window.geometry", f"the window has no readable geometry: {exc}")

    def focus_window(self, win: Any) -> Any:
        """Restore if minimised, then activate -- the original behaviour."""
        from .base import Unavailable as _Unavailable

        try:
            if win.isMinimized:
                win.restore()
            win.activate()
        except Exception as exc:
            return _Unavailable("window.focus", f"could not activate {win.title!r}: {exc}")
        return f"focused: {win.title}"

    def close_window(self, win: Any) -> Any:
        from .base import Unavailable as _Unavailable

        try:
            win.close()
        except Exception as exc:
            return _Unavailable("window.close", f"could not close {win.title!r}: {exc}")
        return f"closed: {win.title}"

    def move_resize_window(
        self, win: Any, x: int | None, y: int | None, width: int | None, height: int | None
    ) -> Any:
        """Move/resize through pygetwindow, keeping the original call shape."""
        from .base import Unavailable as _Unavailable

        try:
            if win.isMinimized or win.isMaximized:
                win.restore()
            if x is not None or y is not None:
                win.moveTo(
                    int(x if x is not None else win.left),
                    int(y if y is not None else win.top),
                )
            if width is not None or height is not None:
                win.resizeTo(
                    int(width if width is not None else win.width),
                    int(height if height is not None else win.height),
                )
        except Exception as exc:
            return _Unavailable("window.geometry", f"could not move {win.title!r}: {exc}")
        geometry = self.window_geometry_of(win)
        if isinstance(geometry, Unavailable):
            return f"OK: {win.title!r} moved; the new geometry could not be read back"
        return (
            f"OK: {win.title!r} -> pos=({geometry.x},{geometry.y}) "
            f"size={geometry.width}x{geometry.height}"
        )

    def set_window_state(self, win: Any, state: str) -> Any:
        """The original snap/max/min logic, unchanged for Windows."""
        from .base import Unavailable as _Unavailable

        size = self.screen_size()
        if isinstance(size, _Unavailable):
            return size
        w, h = size
        try:
            if state == "minimize":
                win.minimize()
            elif state == "maximize":
                win.maximize()
            elif state == "restore":
                win.restore()
            elif state == "snap_left":
                win.restore()
                win.moveTo(0, 0)
                win.resizeTo(w // 2, h - 40)
            elif state == "snap_right":
                win.restore()
                win.moveTo(w // 2, 0)
                win.resizeTo(w // 2, h - 40)
            else:
                return _Unavailable("window.state", f"unknown window state {state!r}")
        except Exception as exc:
            return _Unavailable("window.state", f"could not set {win.title!r} to {state}: {exc}")
        return f"OK: set {win.title!r} -> {state}"

    # -- capability reporting ----------------------------------------------

    def capability_probes(self) -> dict[str, Any]:
        """Windows is the reference platform, so most things are simply there.

        The two that can genuinely be missing are the GUI libraries (no
        pygetwindow/pyautogui in the venv) and toast notifications (no
        windows-toasts package). Both are reported, never assumed.
        """
        from .caps import Capability, State

        probes: dict[str, Any] = {}

        try:
            gui_libs.pygetwindow()
            gui_libs.pyautogui()
            gui_ok = True
            gui_reason = ""
        except RuntimeError as exc:
            gui_ok = False
            gui_reason = str(exc)

        if gui_ok:
            available = Capability("", State.AVAILABLE, "pygetwindow and pyautogui are importable.")
            for name in (
                "screen.capture", "screen.monitors", "mouse.move", "mouse.click",
                "mouse.drag", "mouse.scroll", "keyboard.type", "keyboard.press",
                "window.list", "window.focus", "window.close", "window.geometry",
                "window.state", "clipboard.get", "clipboard.set", "clipboard.image",
            ):
                probes[name] = available
            probes["power.lock"] = Capability("", State.AVAILABLE, "The workstation can be locked natively.")
        else:
            blocked = Capability(
                "", State.NEEDS_PACKAGE, gui_reason,
                "Install the Windows extras: pip install -r requirements.txt",
            )
            for name in (
                "screen.capture", "screen.monitors", "mouse.move", "mouse.click",
                "mouse.drag", "mouse.scroll", "keyboard.type", "keyboard.press",
                "window.list", "window.focus", "window.close", "window.geometry",
                "window.state",
            ):
                probes[name] = blocked
            probes["clipboard.get"] = Capability(
                "", State.AVAILABLE, "pyperclip is a hard dependency."
            )
            probes["clipboard.set"] = probes["clipboard.get"]
            probes["clipboard.image"] = Capability(
                "", State.NEEDS_PACKAGE, "Clipboard images need Pillow plus win32clipboard.",
                "pip install pillow pywin32",
            )
            probes["power.lock"] = Capability(
                "", State.AVAILABLE, "LockWorkStation needs no extra package."
            )

        probes["system.metrics"] = Capability("", State.AVAILABLE, "psutil plus Windows counters.")
        probes["power.battery"] = Capability("", State.AVAILABLE, "psutil reports battery status.")

        import importlib.util as _ilu

        toast_installed = any(
            _ilu.find_spec(mod) is not None for mod in ("windows_toasts", "win10toast")
        )
        if toast_installed:
            probes["notification.desktop"] = Capability(
                "", State.AVAILABLE, "A toast library is installed."
            )
        else:
            probes["notification.desktop"] = Capability(
                "", State.NEEDS_PACKAGE,
                "No toast library is installed.",
                "pip install windows-toasts, or set features.notifications.provider to ntfy.",
            )

        probes["power.prevent_sleep"] = Capability("", State.AVAILABLE, "SetThreadExecutionState.")
        probes["power.volume"] = Capability("", State.AVAILABLE, "Core Audio via pycaw.")
        probes["autostart"] = Capability("", State.AVAILABLE, "A Startup shortcut can be written.")

        from .caps import Capability as _Cap

        return {
            name: _Cap(name, cap.state, cap.reason, cap.remediation)
            for name, cap in probes.items()
        }

    # -- clipboard ---------------------------------------------------------

    def clipboard_get(self) -> str | Unavailable:
        """Current clipboard text (may be empty)."""
        import pyperclip

        return pyperclip.paste()

    def clipboard_set(self, text: str) -> None | Unavailable:
        """Replace clipboard text."""
        import pyperclip

        pyperclip.copy(text)
        return None

    def clipboard_image(self) -> Any | Unavailable:
        """A PIL image from the clipboard, or `Unavailable`."""
        from PIL import ImageGrab

        grabbed = ImageGrab.grabclipboard()
        if grabbed is None or isinstance(grabbed, list):
            return Unavailable(
                "clipboard.image", "No bitmap image currently on the Windows clipboard."
            )
        return grabbed

    # -- shell / processes -------------------------------------------------

    def shell_command(self, command: str, shell: str) -> list[str]:
        """argv that runs `command` in the named shell."""
        if shell == "cmd":
            return ["cmd", "/d", "/c", command]
        if shell == "sh":
            return ["sh", "-c", command]
        return [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command,
        ]

    def shell_names(self) -> list[str]:
        """Shells this platform accepts, the default first."""
        return ["powershell", "cmd", "sh"]

    def resolve_shell(self, shell: str) -> str | Unavailable:
        """Pick a shell the user asked for, or explain why it is not here."""
        available = self.shell_names()
        wanted = (shell or "").strip().lower()
        if not wanted:
            return available[0]
        if wanted in available:
            return wanted
        return Unavailable(
            f"shell.{wanted}",
            f"The {wanted!r} shell is not available on this {self.name} host.",
            f"Accepted shells: {', '.join(available)}.",
        )

    def spawn_shell(self, command: str, shell: str) -> dict[str, Any]:
        """Keyword arguments for `subprocess.run`/`Popen` on this platform.

        Deliberately does not carry `cwd`: the caller owns it, and sending it
        twice raises `TypeError`.
        """
        return {"creationflags": CREATE_NO_WINDOW}

    def headless_kwargs(self) -> dict[str, Any]:
        """Keep a console-window-flashing child invisible."""
        return {"creationflags": CREATE_NO_WINDOW}

    def list_processes(self, name_filter: str) -> str:
        """The tool's process listing."""
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        ).stdout
        rows = []
        needle = name_filter.lower().strip()
        for line in out.splitlines():
            if not line.strip():
                continue
            if needle and needle not in line.lower():
                continue
            rows.append(line)
        if not rows:
            return "No matching processes."
        return "\n".join(rows[:200]) + f"\n[total shown: {len(rows)}]"

    def kill_process(self, pid: int, force: bool) -> str:
        """The tool's kill result."""
        args = ["taskkill", "/PID", str(pid), "/T"]
        if force:
            args.append("/F")
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
        return f"exit={proc.returncode}\n{proc.stdout.strip()}\n{proc.stderr.strip()}".strip()

    def kill_pid_tree(self, pid: int) -> None:
        """Best-effort process-tree termination used by the job manager."""
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=CREATE_NO_WINDOW,
        )

    def hidden_console_kwargs(self) -> dict[str, Any]:
        """Suppress the console window a helper process would otherwise open.

        Equivalent to `headless_kwargs`; both exist because the call sites
        differ in intent and this name reads better where a PowerShell or
        probe process is spawned.
        """
        return {"creationflags": CREATE_NO_WINDOW}

    def detached_kwargs(self) -> dict[str, Any]:
        """Kwargs for a long-lived child that must outlive its parent.

        On Windows this is a new process group with no console; elsewhere it is
        a new session, which is what `start_new_session` means.
        """
        return {
            "creationflags": CREATE_NO_WINDOW
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        }

    def pid_alive(self, pid: int) -> bool:
        """Whether a process with this pid still exists."""
        if pid <= 0:
            return False
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        ).stdout
        return str(pid) in out

    def open_target(self, target: str, arguments: str) -> str:
        """The `open_application` result."""
        import shlex

        if arguments:
            argv = [target, *shlex.split(arguments, posix=False)]
            proc = subprocess.Popen(argv, shell=False, creationflags=CREATE_NEW_CONSOLE)
            time.sleep(1.0)
            return f"launched pid={proc.pid}: {target} {arguments}".strip()
        os.startfile(target)
        time.sleep(1.0)
        return f"launched: {target}"
    # -- metrics -----------------------------------------------------------

    def metrics(self) -> SystemMetrics | Unavailable:
        """CPU, RAM and process counts."""
        mem = _MemStatus()
        mem.dwLength = ctypes.sizeof(_MemStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))

        total_gb = mem.ullTotalPhys / 1024**3
        free_gb = mem.ullAvailPhys / 1024**3

        try:
            import psutil  # type: ignore

            cpu_pct = psutil.cpu_percent(interval=0.2)
            procs = len(psutil.pids())
        except Exception:
            cpu_pct = "n/a"
            procs = "n/a"

        return SystemMetrics(
            ram_total_gb=total_gb,
            ram_free_gb=free_gb,
            ram_used_pct=mem.dwMemoryLoad,
            cpu_pct=cpu_pct if isinstance(cpu_pct, float) else 0.0,
            cpu_pct_display=cpu_pct,
            process_count=procs,
        )

    def cpu_percent(self) -> float:
        """Sampled CPU load for the dashboard, 0.0 when unmeasurable."""
        try:
            import psutil  # type: ignore

            return float(psutil.cpu_percent(interval=0.2))
        except Exception:
            return 0.0

    def disk_roots(self) -> Sequence[str]:
        """Filesystem roots to report free space for."""
        return ["C:\\"]

    def disk_usage(self, root: str) -> tuple[float, float, float]:
        """(total_gb, free_gb, used_pct) for a root."""
        disk = shutil.disk_usage(root)
        used_pct = (disk.used / disk.total * 100) if disk.total else 0.0
        return disk.total / 1024**3, disk.free / 1024**3, used_pct

    def session_user(self) -> str:
        """The env var Windows reports the console user in."""
        return os.environ.get("USERNAME", "?")

    def session_name(self) -> str:
        """The env var Windows reports the console session in."""
        return os.environ.get("SESSIONNAME", "none")

    # -- power -------------------------------------------------------------

    def battery_state(self) -> BatteryState | Unavailable:
        """Battery and AC state for `get_battery_info`."""
        st = _SYSTEM_POWER_STATUS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
            return Unavailable("power.battery", "GetSystemPowerStatus failed")
        ac = {0: "Battery (unplugged)", 1: "AC Power (plugged in)"}.get(
            st.ACLineStatus, "Unknown"
        )
        pct = (
            f"{st.BatteryLifePercent}%"
            if 0 <= st.BatteryLifePercent <= 100
            else "unknown"
        )
        mins = (
            f"{st.BatteryLifeTime // 60} min"
            if st.BatteryLifeTime != 0xFFFFFFFF
            else "n/a"
        )
        saver = "ON" if st.SystemStatusFlag == 1 else "OFF"
        return BatteryState(power=ac, percent=pct, remaining=mins, saver=saver)

    def prevent_sleep(self, enabled: bool, keep_display_on: bool) -> str | Unavailable:
        """Toggle sleep prevention; return the tool's line."""
        flags = ES_CONTINUOUS
        if enabled:
            flags |= ES_SYSTEM_REQUIRED
            if keep_display_on:
                flags |= ES_DISPLAY_REQUIRED
        res = ctypes.windll.kernel32.SetThreadExecutionState(flags)
        if res == 0:
            return "ERROR: SetThreadExecutionState failed"
        return (
            f"OK: sleep prevention {'ENABLED' if enabled else 'DISABLED'} "
            f"(keep_display_on={keep_display_on})"
        )

    def _press_vk(self, vk: int, times: int = 1) -> None:
        u32 = ctypes.windll.user32
        for _ in range(max(1, min(times, 50))):
            u32.keybd_event(vk, 0, 0, 0)
            u32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)

    def set_volume(self, action: str, steps: int) -> str | Unavailable:
        """Change master volume; return the tool's line."""
        steps = max(1, min(int(steps), 50))
        if action == "mute":
            self._press_vk(VK_VOLUME_MUTE, 1)
        elif action == "up":
            self._press_vk(VK_VOLUME_UP, steps)
        else:
            self._press_vk(VK_VOLUME_DOWN, steps)
        return f"OK: volume {action}" + (f" ({steps} steps)" if action != "mute" else "")

    def lock_screen(self) -> str | Unavailable:
        """Lock the desktop; return the tool's line."""
        ok = ctypes.windll.user32.LockWorkStation()
        return "OK: screen locked" if ok else "ERROR: LockWorkStation failed"
    # -- autostart ---------------------------------------------------------

    def autostart_path(self) -> str | Unavailable:
        """Where this platform records "run at login" for this app."""
        appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return str(
            Path(appdata)
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
            / "Startup"
            / "Gemini PC Agent.lnk"
        )

    def autostart_enabled(self) -> bool | Unavailable:
        """Whether the autostart entry exists."""
        path = self.autostart_path()
        if isinstance(path, Unavailable):
            return path
        return Path(path).exists()

    def set_autostart(self, enabled: bool) -> Any:
        """Install or remove the autostart entry via the existing script."""
        base = Path(__file__).resolve().parent.parent
        script = base / "install-autostart.ps1"
        flag = "-Install" if enabled else "-Uninstall"
        return subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script),
                flag,
            ],
            cwd=str(base),
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )

    # -- notification ------------------------------------------------------

    def notify(self, title: str, message: str) -> tuple[bool, str]:
        """Desktop notification: (delivered, detail)."""
        safe_title = title.replace("'", "''")[:120]
        safe_msg = message.replace("'", "''")[:400]
        ps_script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null; "
            "$t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
            "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); "
            "$nodes = $t.GetElementsByTagName('text'); "
            f"$nodes.Item(0).AppendChild($t.CreateTextNode('{safe_title}')) > $null; "
            f"$nodes.Item(1).AppendChild($t.CreateTextNode('{safe_msg}')) > $null; "
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($t); "
            "$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Gemini PC Agent'); "
            "$notifier.Show($toast)"
        )
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                ps_script,
            ],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=CREATE_NO_WINDOW,
        )
        if proc.returncode == 0:
            return True, "Windows toast sent"
        return False, (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()

    # -- binaries ----------------------------------------------------------

    def find_binary(self, name: str) -> str | None:
        """Locate an external executable for the tunnel/watchdog."""
        known = {
            "tailscale": r"C:\Program Files\Tailscale\tailscale.exe",
            "cloudflared": r"C:\Program Files (x86)\cloudflared\cloudflared.exe",
        }
        candidate = known.get(name)
        if candidate and Path(candidate).exists():
            return candidate
        return shutil.which(name)

    # -- platform glue -----------------------------------------------------

    def creation_flags(
        self, *, new_group: bool = False, detached: bool = False
    ) -> int:
        """`subprocess` creation flags for a detached helper process."""
        flags = CREATE_NO_WINDOW
        if new_group:
            flags |= CREATE_NEW_PROCESS_GROUP
        if detached:
            flags |= DETACHED_PROCESS
        return flags

    def ignore_console_signals(self) -> None:
        """Make the watchdog immune to console teardown.

        The watchdog is launched through `cmd.exe /c ...`, so it shares a
        console with that wrapper. When the wrapper is torn down, Windows
        sends CTRL_C_EVENT to the whole console group, which used to kill the
        watchdog while the MCP server survived.
        """
        import signal

        for name in ("SIGINT", "SIGBREAK", "SIGTERM"):
            sig = getattr(signal, name, None)
            if sig is None:
                continue
            try:
                signal.signal(sig, signal.SIG_IGN)
            except (OSError, ValueError):
                pass

    def venv_python(self) -> str:
        """The interpreter the watchdog should spawn children with."""
        base = Path(__file__).resolve().parent.parent
        return str(base / ".venv" / "Scripts" / "python.exe")
