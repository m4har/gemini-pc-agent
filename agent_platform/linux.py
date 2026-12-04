"""Linux backend: X11 control, with Wayland refusal where it is honest.

Windows semantics are the reference. Two things are genuinely different and
this file is where they are decided:

* **Wayland.** A Wayland session has no X11 display a server can scrape, so
  screenshots and synthetic input are refused with the compositor's own
  reason and the package that would help — never a stack trace.
* **Coordinates.** Everything returned here is in the same space
  `mouse_move` consumes: root-window pixels. Multi-monitor captures carry
  their origin so `take_screenshot(grid=True)` draws the right numbers.
"""

from __future__ import annotations

import os
import shutil
import time
from typing import Any, Sequence

from . import _x11
from ._posix import PosixBackend
from .base import MonitorBounds, MouseClick, MouseDrag, MousePosition, Unavailable

# The key a synthetic paste uses: X11 calls it `Control_L`, not `ctrl`.
_MODIFIER_KEYSYMS = {
    "ctrl": "Control_L",
    "control": "Control_L",
    "alt": "Alt_L",
    "shift": "Shift_L",
    "command": "Super_L",
    "win": "Super_L",
    "cmd": "Super_L",
}

# Names `press_key` accepts, mapped to the keysym X11 knows.
_NAMED_KEYSYMS = {
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "tab": "Tab",
    "space": "space",
    "backspace": "BackSpace",
    "delete": "Delete",
    "del": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "Prior",
    "pagedown": "Next",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
}

_PASTE_PACKAGES = "Install xclip (Debian/Ubuntu) or xsel (Fedora) for clipboard paste."


class Backend(PosixBackend):
    """Linux. X11 today; Wayland reports what the compositor took away."""

    name = "linux"

    # -- session -----------------------------------------------------------

    def _wayland(self) -> bool:
        return bool(os.environ.get("WAYLAND_DISPLAY"))

    def display(self) -> _x11.X11Display:
        """An X connection for this process, or one that knows why it has none."""
        if self._wayland() and not os.environ.get("DISPLAY"):
            display = _x11.X11Display("")
            display.lost_reason = (
                "This is a Wayland session: no X11 display is available for "
                "screen capture or synthetic input."
            )
            return display
        return _x11.X11Display.open(os.environ.get("DISPLAY", ""))

    def require_desktop(self) -> None:
        """Refuse GUI control unless an X display is actually reachable."""
        display = self.display()
        if display:
            display.close()
            return
        raise RuntimeError(
            display.lost_reason
            or "No X11 display is reachable, so GUI control is unavailable."
        )

    def _gui_unavailable(self, capability: str) -> Unavailable:
        display = self.display()
        if display:
            display.close()
            return Unavailable(capability, "The X11 display could not be used.")
        remediation = None
        if self._wayland():
            remediation = (
                "Wayland does not allow this. Log in with an X11 session, or "
                "run under XWayland with DISPLAY set."
            )
        return Unavailable(capability, display.lost_reason or "No X11 display.", remediation)

    # -- screen ------------------------------------------------------------

    def list_monitors(self) -> Sequence[MonitorBounds] | Unavailable:
        display = self.display()
        if not display:
            return Unavailable(
                "screen.monitors", display.lost_reason or "No X11 display."
            )
        try:
            return display.monitors()
        finally:
            display.close()

    def screen_size(self) -> tuple[int, int] | Unavailable:
        display = self.display()
        if not display:
            return Unavailable("screen.size", display.lost_reason or "No X11 display.")
        try:
            return display.screen_size()
        finally:
            display.close()

    def cursor_position(self) -> MousePosition | Unavailable:
        display = self.display()
        if not display:
            return Unavailable("screen.cursor", display.lost_reason or "No X11 display.")
        try:
            x, y = display.pointer()
            return MousePosition(x, y)
        finally:
            display.close()

    def cursor_on_screen(self, x: int, y: int) -> bool | Unavailable:
        for monitor in self._monitors_or_empty():
            if monitor.left <= x < monitor.right and monitor.top <= y < monitor.bottom:
                return True
        return False

    def _monitors_or_empty(self) -> list[MonitorBounds]:
        monitors = self.list_monitors()
        if isinstance(monitors, Unavailable):
            return []
        return list(monitors)

    def capture_screen(
        self, *, window_title: str = "", region: str = "", monitor: int | None = None
    ) -> Any:
        display = self.display()
        if not display:
            return Unavailable(
                "screen.capture",
                display.lost_reason or "No X11 display.",
                "Wayland does not allow screen capture. Use an X11 session."
                if self._wayland()
                else None,
            )
        try:
            if window_title.strip():
                return self._capture_window(display, window_title.strip())
            if region.strip():
                parts = [int(p.strip()) for p in region.split(",")]
                if len(parts) != 4:
                    raise ValueError("region must be 'x,y,w,h'")
                rx, ry, rw, rh = parts
                return display.grab(rx, ry, rw, rh)
            return self._capture_monitor(display, monitor)
        except ValueError as exc:
            raise ValueError(str(exc)) from exc
        finally:
            display.close()

    def _capture_window(self, display: _x11.X11Display, needle: str) -> Any:
        for wid, title in display.windows():
            if needle.lower() in title.lower():
                geometry = display.window_geometry(wid)
                if geometry is None:
                    raise ValueError(f"No geometry for window {title!r}")
                x, y, w, h = geometry
                return display.grab(x, y, w, h)
        raise ValueError(f"No window matching {needle!r}")

    def _capture_monitor(self, display: _x11.X11Display, monitor: int | None) -> Any:
        monitors = display.monitors()
        if monitor is not None:
            if monitor == 0:
                # Every monitor combined: the root window already is that.
                w, h = display.screen_size()
                return display.grab(0, 0, w, h)
            index = int(monitor) - 1
            if index < 0 or index >= len(monitors):
                raise ValueError(
                    f"Monitor {monitor} does not exist; this host has "
                    f"{len(monitors)} (1..{len(monitors)}), 0 = all."
                )
            box = monitors[index]
            return display.grab(box.left, box.top, box.right - box.left, box.bottom - box.top)
        box = monitors[0]
        return display.grab(box.left, box.top, box.right - box.left, box.bottom - box.top)

    # -- mouse -------------------------------------------------------------

    def mouse_move(self, x: int, y: int, duration: float) -> Any:
        display = self.display()
        if not display:
            return self._gui_unavailable("mouse.move")
        try:
            start_x, start_y = display.pointer()
            steps = max(1, int(abs(duration) * 60)) if duration else 1
            for step in range(1, steps + 1):
                ratio = step / steps
                px = int(round(start_x + (x - start_x) * ratio))
                py = int(round(start_y + (y - start_y) * ratio))
                display.move_pointer(px, py)
                if duration:
                    time.sleep(abs(duration) / steps)
            return f"Moved to ({x}, {y})"
        except _x11._NoXTest as exc:
            return Unavailable("mouse.move", str(exc), "Install libXtst.").message()
        finally:
            display.close()

    def mouse_click(self, x: int | None, y: int | None, click: MouseClick) -> Any:
        display = self.display()
        if not display:
            return self._gui_unavailable("mouse.click")
        try:
            if x is not None and y is not None:
                display.move_pointer(x, y)
                time.sleep(0.05)
            count = 2 if click.double else max(1, int(click.clicks))
            display.click(click.button, count, float(click.interval or 0.08))
            where = f"({x}, {y})" if x is not None else "current position"
            return f"Clicked {click.button} x{count} at {where}"
        except _x11._NoXTest as exc:
            return Unavailable("mouse.click", str(exc), "Install libXtst.").message()
        finally:
            display.close()

    def mouse_drag(self, drag: MouseDrag) -> Any:
        display = self.display()
        if not display:
            return self._gui_unavailable("mouse.drag")
        try:
            display.drag(drag)
            return (
                f"Dragged from ({drag.start_x}, {drag.start_y}) to "
                f"({drag.end_x}, {drag.end_y})"
            )
        except _x11._NoXTest as exc:
            return Unavailable("mouse.drag", str(exc), "Install libXtst.").message()
        finally:
            display.close()

    def mouse_scroll(self, clicks: int, x: int | None, y: int | None) -> Any:
        display = self.display()
        if not display:
            return self._gui_unavailable("mouse.scroll")
        try:
            if x is not None and y is not None:
                display.move_pointer(x, y)
                time.sleep(0.05)
            display.scroll(clicks)
            return f"Scrolled {clicks} click(s)"
        except _x11._NoXTest as exc:
            return Unavailable("mouse.scroll", str(exc), "Install libXtst.").message()
        finally:
            display.close()

    # -- keyboard ----------------------------------------------------------

    def _paste_tool(self) -> str | None:
        """Whichever clipboard tool is installed, or None."""
        for tool in ("xclip", "xsel"):
            if shutil.which(tool):
                return tool
        return None

    def type_text(self, text: str, use_clipboard: bool, press_enter: bool) -> Any:
        display = self.display()
        if not display:
            return self._gui_unavailable("keyboard.type")
        try:
            if use_clipboard and self._paste_tool():
                self._paste(display, text)
            else:
                self._type_keysyms(display, text)
            if press_enter:
                code = display.keycode("Return")
                if code:
                    display.tap(code)
            return f"Typed {len(text)} chars"
        except _x11._NoXTest as exc:
            return Unavailable(
                "keyboard.type", str(exc), "Install libXtst."
            ).message()
        finally:
            display.close()

    def _paste(self, display: _x11.X11Display, text: str) -> None:
        """Put text on the clipboard, then send Ctrl+V."""
        tool = self._paste_tool()
        import subprocess

        if tool == "xclip":
            argv = ["xclip", "-selection", "clipboard"]
            payload = text.encode("utf-8")
        else:
            argv = ["xsel", "--clipboard", "--input"]
            payload = text.encode("utf-8")
        subprocess.run(argv, input=payload, capture_output=True, check=False)
        time.sleep(0.1)
        ctrl = display.keycode(_MODIFIER_KEYSYMS["ctrl"])
        v_key = display.keycode("v")
        if ctrl and v_key:
            display.tap(v_key, modifier=ctrl)

    def _type_keysyms(self, display: _x11.X11Display, text: str) -> None:
        """Type character by character through XTest.

        Each character is looked up as a keysym first (`a`, `space`, `1`), and
        anything with no direct keysym is skipped rather than guessed, so a
        missing glyph never silently types the wrong key.
        """
        for char in text:
            name = _char_keysym(char)
            code = display.keycode(name) if name else None
            if code:
                display.tap(code)

    def press_key(self, key: str) -> Any:
        display = self.display()
        if not display:
            return self._gui_unavailable("keyboard.press")
        try:
            parts = [p.strip().lower() for p in key.replace("-", "+").split("+") if p.strip()]
            if not parts:
                return "ERROR: no key given"
            names = [self._keysym_for(part) for part in parts]
            missing = [
                part for part, name in zip(parts, names) if name is None
            ]
            if missing:
                return f"ERROR: unknown key {missing[0]!r}"
            codes = [code for code in (display.keycode(name) for name in names if name) if code]
            if len(codes) != len(names):
                return f"ERROR: key {key!r} has no keycode on this keyboard layout"
            *modifiers, final = codes
            assert final is not None
            for code in modifiers:
                _x11._LIBS.xtst.XTestFakeKeyEvent(display.display, code, 1, 0)
            display.tap(final)
            for code in reversed(modifiers):
                _x11._LIBS.xtst.XTestFakeKeyEvent(display.display, code, 0, 0)
            _x11._LIBS.x11.XFlush(display.display)
            return f"Pressed {key}"
        except _x11._NoXTest as exc:
            return Unavailable("keyboard.press", str(exc), "Install libXtst.").message()
        finally:
            display.close()

    def _keysym_for(self, part: str) -> str | None:
        """X keysym name for one chunk of a key combination."""
        if part in _MODIFIER_KEYSYMS:
            return _MODIFIER_KEYSYMS[part]
        if part in _NAMED_KEYSYMS:
            return _NAMED_KEYSYMS[part]
        if len(part) == 1:
            return _char_keysym(part)
        # f1..f24 and anything else X names directly.
        return part.capitalize() if part.startswith("f") and part[1:].isdigit() else part

    def key_aliases(self) -> dict[str, str]:
        """POSIX hotkeys use command where Windows uses ctrl."""
        aliases = dict(super().key_aliases())
        aliases.update({"ctrl": "ctrl", "command": "command", "win": "command"})
        return aliases

    # -- windows -----------------------------------------------------------

    def list_windows(self) -> Sequence[Any] | Unavailable:
        display = self.display()
        if not display:
            return self._gui_unavailable("window.list")
        try:
            from .base import WindowInfo

            return [
                WindowInfo(handle=f"0x{wid:08X}", title=title, active=False)
                for wid, title in display.windows()
            ]
        finally:
            display.close()

    def find_window(self, title_filter: str) -> Any | None:
        windows = self.list_windows()
        if isinstance(windows, Unavailable):
            return None
        needle = title_filter.lower().strip()
        for win in windows:
            if win.title and needle in win.title.lower():
                return win
        return None

    def window_handle(self, win: Any) -> str:
        """The handle text `list_windows` prints."""
        return win.handle

    # Window mutation goes through the X11 client that already exists; there is
    # no window-manager library in the dependency set, and XMoveResizeWindow
    # plus EWMH client messages are what a WM library wraps anyway.

    @staticmethod
    def _wid(win: Any) -> int | None:
        """Parse the `0x...` handle back into an X window id."""
        handle = str(getattr(win, "handle", ""))
        try:
            return int(handle, 16) if handle else None
        except ValueError:
            return None

    def window_geometry_of(self, win: Any) -> Any:
        from .base import WindowGeometry

        wid = self._wid(win)
        if wid is None:
            return Unavailable("window.geometry", f"{win.handle!r} is not an X11 window id")
        display = self.display()
        if not display:
            return self._gui_unavailable("window.geometry")
        try:
            geometry = display.window_geometry(wid)
            if geometry is None:
                return Unavailable("window.geometry", "the window no longer exists")
            x, y, w, h = geometry
            return WindowGeometry(x=x, y=y, width=w, height=h)
        finally:
            display.close()

    def focus_window(self, win: Any) -> Any:
        wid = self._wid(win)
        if wid is None:
            return Unavailable("window.focus", f"{win.handle!r} is not an X11 window id")
        display = self.display()
        if not display:
            return self._gui_unavailable("window.focus")
        try:
            display.raise_window(wid)
        except Exception as exc:
            return Unavailable("window.focus", f"could not raise {win.title!r}: {exc}")
        finally:
            display.close()
        return f"focused: {win.title}"

    def close_window(self, win: Any) -> Any:
        """Ask the window to close via `_NET_CLOSE_WINDOW`.

        A polite request, not a kill: the application gets to prompt about
        unsaved work, which is what a user means by "close".
        """
        wid = self._wid(win)
        if wid is None:
            return Unavailable("window.close", f"{win.handle!r} is not an X11 window id")
        display = self.display()
        if not display:
            return self._gui_unavailable("window.close")
        try:
            display.close_window(wid)
        except Exception as exc:
            return Unavailable("window.close", f"could not close {win.title!r}: {exc}")
        finally:
            display.close()

        # Without a window manager there is nobody to relay the request, and
        # even with one the app may be showing a save prompt. Report which.
        import time as _time

        deadline = _time.monotonic() + 0.6
        while True:
            check = self.display()
            if not check:
                break
            try:
                gone = not check.window_is_mapped(wid)
            finally:
                check.close()
            if gone:
                return f"closed: {win.title}"
            if _time.monotonic() >= deadline:
                return (
                    f"close requested: {win.title} (still open, so the application "
                    "is either prompting or no window manager is running)"
                )
            _time.sleep(0.1)

    def move_resize_window(
        self, win: Any, x: int | None, y: int | None, width: int | None, height: int | None
    ) -> Any:
        wid = self._wid(win)
        if wid is None:
            return Unavailable("window.geometry", f"{win.handle!r} is not an X11 window id")
        display = self.display()
        if not display:
            return self._gui_unavailable("window.geometry")
        try:
            if not display.move_resize_window(wid, x, y, width, height):
                return Unavailable("window.geometry", "the window no longer exists")
            geometry = display.window_geometry(wid)
        finally:
            display.close()
        if geometry is None:
            return f"OK: {win.title!r} moved; the new geometry could not be read back"
        gx, gy, gw, gh = geometry
        return f"OK: {win.title!r} -> pos=({gx},{gy}) size={gw}x{gh}"

    def set_window_state(self, win: Any, state: str) -> Any:
        """EWMH states; snapping is a plain move+resize to half the screen."""
        wid = self._wid(win)
        if wid is None:
            return Unavailable("window.state", f"{win.handle!r} is not an X11 window id")
        display = self.display()
        if not display:
            return self._gui_unavailable("window.state")
        try:
            if state in ("minimize", "maximize", "restore"):
                if not display.set_window_state(wid, state):
                    return Unavailable("window.state", f"unknown window state {state!r}")
            elif state in ("snap_left", "snap_right"):
                size = display.screen_size()
                if size is None:
                    return Unavailable("window.state", "the screen size could not be read")
                w, h = size
                left = 0 if state == "snap_left" else w // 2
                display.move_resize_window(wid, left, 0, w // 2, h - 40)
            else:
                return Unavailable("window.state", f"unknown window state {state!r}")
        except Exception as exc:
            return Unavailable("window.state", f"could not set {win.title!r} to {state}: {exc}")
        finally:
            display.close()
        return f"OK: set {win.title!r} -> {state}"


    # -- capability reporting ----------------------------------------------

    def capability_probes(self) -> dict[str, Any]:
        """What this Linux host can actually do, and what it would need.

        Probes are read-only: they check for a reachable display and for the
        binaries a capability would shell out to. They never perform the
        action, so asking for a report cannot move the mouse or lock the
        screen.
        """
        from .caps import Capability, State

        probes: dict[str, Any] = {}

        display = self.display()
        x_ok = bool(display)
        if display:
            display.close()

        if x_ok:
            available = Capability("", State.AVAILABLE, "X11 display reachable.")
            probes.update(
                {
                    "screen.capture": available,
                    "screen.monitors": available,
                    "mouse.move": available,
                    "mouse.click": available,
                    "mouse.drag": available,
                    "mouse.scroll": available,
                    "keyboard.type": available,
                    "keyboard.press": available,
                    "window.list": available,
                    "window.focus": available,
                    "window.close": available,
                    "window.geometry": available,
                    "window.state": available,
                }
            )
        else:
            wayland = self._wayland()
            reason = (
                "This is a Wayland session: no X11 display is exposed for "
                "capture or synthetic input."
                if wayland
                else "No X11 display is reachable (DISPLAY is unset or the server is down)."
            )
            remediation = (
                "Log in with an X11 session, or run the agent inside the "
                "user's graphical session with DISPLAY set."
                if wayland
                else "Start a graphical session, or export DISPLAY for a headless X server (Xvfb)."
            )
            for name in (
                "screen.capture", "screen.monitors", "mouse.move", "mouse.click",
                "mouse.drag", "mouse.scroll", "keyboard.type", "keyboard.press",
                "window.list", "window.focus", "window.close", "window.geometry",
                "window.state",
            ):
                probes[name] = Capability(name, State.UNSUPPORTED, reason, remediation)

        # Clipboard: a CLI tool or Tk, either one is enough.
        if self._clipboard_reader() or _tk_available():
            probes["clipboard.get"] = Capability("", State.AVAILABLE, "A clipboard reader is available.")
        else:
            probes["clipboard.get"] = Capability(
                "", State.NEEDS_PACKAGE,
                "No clipboard reader is installed and tkinter is missing.",
                self._clipboard_hint(),
            )
        if self._clipboard_writer() or _tk_available():
            probes["clipboard.set"] = Capability("", State.AVAILABLE, "A clipboard writer is available.")
        else:
            probes["clipboard.set"] = Capability(
                "", State.NEEDS_PACKAGE,
                "No clipboard writer is installed and tkinter is missing.",
                self._clipboard_hint(),
            )
        probes["clipboard.image"] = Capability(
            "", State.NEEDS_PACKAGE,
            "Reading an image off the clipboard needs an image-aware tool.",
            "Use take_screenshot and read the file instead.",
        )

        probes["system.metrics"] = Capability("", State.AVAILABLE, "Read from /proc and psutil.")

        battery = self._battery_sysfs()
        if isinstance(battery, dict) and battery.get("present"):
            probes["power.battery"] = Capability("", State.AVAILABLE, "A battery is present.")
        else:
            probes["power.battery"] = Capability(
                "", State.UNSUPPORTED, "This machine has no battery."
            )

        if shutil.which("systemd-inhibit"):
            probes["power.prevent_sleep"] = Capability("", State.AVAILABLE, "systemd-inhibit is installed.")
        else:
            probes["power.prevent_sleep"] = Capability(
                "", State.NEEDS_PACKAGE,
                "systemd-inhibit is not installed.",
                "Install systemd, which most distributions ship.",
            )

        if self._volume_command("up", 5):
            probes["power.volume"] = Capability("", State.AVAILABLE, "An audio mixer command is available.")
        else:
            probes["power.volume"] = Capability(
                "", State.NEEDS_PACKAGE,
                "No mixer command is installed (pactl, wpctl, amixer).",
                "Install PipeWire/WirePlumber (wpctl) or ALSA utils (amixer).",
            )

        locker = next((b for b, _ in self._locker_candidates() if shutil.which(b)), None)
        if locker:
            probes["power.lock"] = Capability("", State.AVAILABLE, f"A screen locker is installed ({locker}).")
        else:
            probes["power.lock"] = Capability(
                "", State.NEEDS_PACKAGE,
                "No screen locker is installed.",
                "Install loginctl (systemd), xdg-screensaver, swaylock, or i3lock.",
            )

        if shutil.which("notify-send"):
            probes["notification.desktop"] = Capability("", State.AVAILABLE, "notify-send is installed.")
        else:
            probes["notification.desktop"] = Capability(
                "", State.NEEDS_PACKAGE,
                "notify-send is not installed.",
                "Install libnotify, or set features.notifications.provider to ntfy.",
            )

        probes["autostart"] = Capability("", State.AVAILABLE, "A ~/.config/autostart entry can be written.")
        return {name: caps_with_name for name, caps_with_name in self._named(probes).items()}

    @staticmethod
    def _named(probes: dict[str, Any]) -> dict[str, Any]:
        """Give every Capability the name it is filed under."""
        from .caps import Capability

        return {
            name: Capability(name, cap.state, cap.reason, cap.remediation)
            for name, cap in probes.items()
        }


def _tk_available() -> bool:
    """Whether tkinter can be imported, i.e. whether the Tk clipboard path exists."""
    try:
        import tkinter  # noqa: F401
    except ImportError:
        return False
    return True


def _char_keysym(char: str) -> str | None:
    """X keysym name for a single character, or None when X cannot type it."""
    if char == " ":
        return "space"
    if char == "\n":
        return "Return"
    if char == "\t":
        return "Tab"
    if char == "-":
        return "minus"
    if char == "=":
        return "equal"
    if char.isalnum() and char.isascii():
        return char
    # Anything else (accented letters, emoji) goes through the clipboard path;
    # naming a keysym for them here would be a guess.
    return None
