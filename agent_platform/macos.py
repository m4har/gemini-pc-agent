"""macOS backend: Quartz/CoreGraphics through PyObjC.

Two permissions decide almost everything here, and neither can be granted by
code:

* **Screen Recording** — without it `CGDisplayCreateImage` returns a blank or
  nil image. Reported as `UNAVAILABLE` naming the exact Settings pane.
* **Accessibility** — without it synthetic mouse and keyboard events are
  silently dropped by the window server. Also reported, never retried.

`requirements-macos.txt` already pins the PyObjC frameworks; if they are
missing every capability reports that instead of raising ImportError.
"""

from __future__ import annotations

import time
from typing import Any, Sequence

from ._posix import PosixBackend
from .base import MonitorBounds, MouseClick, MouseDrag, MousePosition, Unavailable

_SCREEN_RECORDING = (
    "Grant Screen Recording to this app in System Settings > Privacy & Security "
    "> Screen Recording, then restart the agent."
)
_ACCESSIBILITY = (
    "Grant Accessibility to this app in System Settings > Privacy & Security > "
    "Accessibility, then restart the agent."
)
_INSTALL = "Install the macOS extras: pip install -r requirements-macos.txt"

# Quartz mouse button constants.
_BUTTONS = {"left": 0, "right": 1, "middle": 2}

# `press_key` names that Quartz does not name the same way.
_NAMED = {
    "enter": "return",
    "return": "return",
    "esc": "escape",
    "escape": "escape",
    "tab": "tab",
    "space": "space",
    "backspace": "delete",
    "delete": "forwarddelete",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "pagedown": "pagedown",
}


class _Quartz:
    """Quartz, imported once, with the reason it is unusable when absent."""

    def __init__(self) -> None:
        self.qc: Any = None
        self.error: str | None = None
        try:
            import Quartz  # type: ignore

            self.qc = Quartz
        except Exception as exc:  # pragma: no cover - macOS only
            self.error = f"PyObjC Quartz is not available ({exc})."


_QUARTZ = _Quartz()


class Backend(PosixBackend):
    """macOS. Quartz for pixels and input; permissions decide what works."""

    name = "macos"

    # -- prerequisites -----------------------------------------------------

    def _quartz(self, capability: str) -> Any | Unavailable:
        if _QUARTZ.qc is None:
            return Unavailable(capability, _QUARTZ.error or "Quartz unavailable.", _INSTALL)
        return _QUARTZ.qc

    def _has_screen_recording(self) -> bool:
        """Whether capture is permitted, by trying the cheapest capture there is."""
        qc = _QUARTZ.qc
        if qc is None:
            return False
        try:
            image = qc.CGDisplayCreateImage(qc.CGMainDisplayID())
            return image is not None
        except Exception:  # pragma: no cover - macOS only
            return False

    def _has_accessibility(self) -> bool:
        """Whether synthetic events are permitted."""
        qc = _QUARTZ.qc
        if qc is None:
            return False
        try:
            # (kCGEventPostToPid is not exposed); the AX API is the honest probe.
            from ApplicationServices import AXIsProcessTrusted  # type: ignore

            return bool(AXIsProcessTrusted())
        except Exception:  # pragma: no cover - macOS only
            return False

    # -- session -----------------------------------------------------------

    def require_desktop(self) -> None:
        """Refuse GUI control when macOS will not let this process have it."""
        if _QUARTZ.qc is None:
            raise RuntimeError(_QUARTZ.error or "Quartz unavailable.")
        if not self._has_screen_recording():
            raise RuntimeError(f"Screen Recording permission not granted. {_SCREEN_RECORDING}")

    # -- screen ------------------------------------------------------------

    def list_monitors(self) -> Sequence[MonitorBounds] | Unavailable:
        qc = self._quartz("screen.monitors")
        if isinstance(qc, Unavailable):
            return qc
        try:
            ids = qc.CGGetActiveDisplayList(16, None, None)[1]
        except Exception as exc:  # pragma: no cover - macOS only
            return Unavailable("screen.monitors", f"CGGetActiveDisplayList failed: {exc}")
        monitors: list[MonitorBounds] = []
        for display_id in ids:
            bounds = qc.CGDisplayBounds(display_id)
            origin, size = bounds.origin, bounds.size
            monitors.append(
                MonitorBounds(
                    int(origin.x),
                    int(origin.y),
                    int(origin.x + size.width),
                    int(origin.y + size.height),
                )
            )
        return monitors or Unavailable("screen.monitors", "No active displays reported.")

    def screen_size(self) -> tuple[int, int] | Unavailable:
        """The main display's pixel size, which is the space mouse calls use."""
        qc = self._quartz("screen.size")
        if isinstance(qc, Unavailable):
            return qc
        bounds = qc.CGDisplayBounds(qc.CGMainDisplayID())
        mode = qc.CGDisplayCopyDisplayMode(qc.CGMainDisplayID())
        if mode is not None:
            return int(mode.pixelWidth()), int(mode.pixelHeight())
        return int(bounds.size.width), int(bounds.size.height)

    def cursor_position(self) -> MousePosition | Unavailable:
        qc = self._quartz("screen.cursor")
        if isinstance(qc, Unavailable):
            return qc
        point = qc.CGEventGetLocation(qc.CGEventCreate(None))
        return MousePosition(int(point.x), int(point.y))

    def cursor_on_screen(self, x: int, y: int) -> bool | Unavailable:
        monitors = self.list_monitors()
        if isinstance(monitors, Unavailable):
            return monitors
        return any(
            box.left <= x < box.right and box.top <= y < box.bottom for box in monitors
        )

    # -- capture -----------------------------------------------------------

    def capture_screen(
        self, *, window_title: str = "", region: str = "", monitor: int | None = None
    ) -> Any:
        qc = self._quartz("screen.capture")
        if isinstance(qc, Unavailable):
            return qc
        if not self._has_screen_recording():
            return Unavailable("screen.capture", _SCREEN_RECORDING, None)

        origin = (0, 0)
        rect = None
        if window_title.strip():
            found = self._window_rect(window_title.strip())
            if found is None:
                raise ValueError(f"No window matching {window_title.strip()!r}")
            rect, origin = found
        elif region.strip():
            parts = [int(p.strip()) for p in region.split(",")]
            if len(parts) != 4:
                raise ValueError("region must be 'x,y,w,h'")
            rx, ry, rw, rh = parts
            rect, origin = ((rx, ry, rw, rh), (rx, ry))
        elif monitor is not None:
            monitors = self.list_monitors()
            if isinstance(monitors, Unavailable):
                return monitors
            if monitor == 0:
                rect = None  # the whole desktop
            else:
                index = int(monitor) - 1
                if index < 0 or index >= len(monitors):
                    raise ValueError(
                        f"Monitor {monitor} does not exist; this host has "
                        f"{len(monitors)} (1..{len(monitors)}), 0 = all."
                    )
                box = monitors[index]
                rect = (box.left, box.top, box.right - box.left, box.bottom - box.top)
                origin = (box.left, box.top)

        image = self._grab(rect)
        if image is None:
            return Unavailable("screen.capture", _SCREEN_RECORDING, None)
        return image, origin

    def _grab(self, rect: tuple[int, int, int, int] | None) -> Any:
        """Capture the desktop or one rectangle, as a PIL image."""
        from PIL import Image

        qc = _QUARTZ.qc
        if rect is None:
            raw = qc.CGDisplayCreateImage(qc.CGMainDisplayID())
            if raw is None:
                # Fall back to a full-screen window list capture for multi-monitor.
                bounds = qc.CGDisplayBounds(qc.CGMainDisplayID())
                rect = (0, 0, int(bounds.size.width), int(bounds.size.height))
        if rect is not None:
            x, y, w, h = rect
            raw = qc.CGDisplayCreateImageForRect(
                qc.CGMainDisplayID(),
                qc.CGRectMake(x, y, w, h),
            )
        if raw is None:
            return None
        width = qc.CGImageGetWidth(raw)
        height = qc.CGImageGetHeight(raw)
        provider = qc.CGImageGetDataProvider(raw)
        data = qc.CGDataProviderCopyData(provider)
        return Image.frombytes("RGBA", (width, height), bytes(data))

    # -- mouse -------------------------------------------------------------

    def _post(self, qc: Any, event_type: int, point: tuple[float, float] | None = None) -> None:
        if point is None:
            event = qc.CGEventCreate(None)
        else:
            event = qc.CGEventCreateMouseEvent(None, event_type, point, 0)
        qc.CGEventPost(qc.kCGHIDEventTap, event)

    def mouse_move(self, x: int, y: int, duration: float) -> Any:
        qc = self._quartz("mouse.move")
        if isinstance(qc, Unavailable):
            return qc
        if not self._has_accessibility():
            return Unavailable("mouse.move", _ACCESSIBILITY, None).message()
        start = self.cursor_position()
        if isinstance(start, Unavailable):
            return start.message()
        steps = max(1, int(abs(duration) * 60)) if duration else 1
        for step in range(1, steps + 1):
            ratio = step / steps
            px = start.x + (x - start.x) * ratio
            py = start.y + (y - start.y) * ratio
            qc.CGWarpMouseCursorPosition((px, py))
            if duration:
                time.sleep(abs(duration) / steps)
        return f"Moved to ({x}, {y})"

    def mouse_click(self, x: int | None, y: int | None, click: MouseClick) -> Any:
        qc = self._quartz("mouse.click")
        if isinstance(qc, Unavailable):
            return qc
        if not self._has_accessibility():
            return Unavailable("mouse.click", _ACCESSIBILITY, None).message()
        if x is not None and y is not None:
            qc.CGWarpMouseCursorPosition((x, y))
            time.sleep(0.05)
        point = qc.CGEventGetLocation(qc.CGEventCreate(None))
        button = _BUTTONS.get(click.button, 0)
        count = 2 if click.double else max(1, int(click.clicks))
        down = qc.kCGEventLeftMouseDown + button * 2
        up = qc.kCGEventLeftMouseUp + button * 2
        for i in range(count):
            qc.CGEventPost(qc.kCGHIDEventTap, qc.CGEventCreateMouseEvent(None, down, point, button))
            qc.CGEventPost(qc.kCGHIDEventTap, qc.CGEventCreateMouseEvent(None, up, point, button))
            if i + 1 < count:
                time.sleep(float(click.interval or 0.08))
        where = f"({x}, {y})" if x is not None else "current position"
        return f"Clicked {click.button} x{count} at {where}"

    def mouse_drag(self, drag: MouseDrag) -> Any:
        qc = self._quartz("mouse.drag")
        if isinstance(qc, Unavailable):
            return qc
        if not self._has_accessibility():
            return Unavailable("mouse.drag", _ACCESSIBILITY, None).message()
        button = _BUTTONS.get(drag.button, 0)
        qc.CGWarpMouseCursorPosition((drag.start_x, drag.start_y))
        time.sleep(0.05)
        qc.CGEventPost(
            qc.kCGHIDEventTap,
            qc.CGEventCreateMouseEvent(
                None, qc.kCGEventLeftMouseDown + button * 2,
                (drag.start_x, drag.start_y), button,
            ),
        )
        steps = max(1, int(abs(drag.duration) * 60))
        for step in range(1, steps + 1):
            ratio = step / steps
            px = drag.start_x + (drag.end_x - drag.start_x) * ratio
            py = drag.start_y + (drag.end_y - drag.start_y) * ratio
            qc.CGEventPost(
                qc.kCGHIDEventTap,
                qc.CGEventCreateMouseEvent(
                    None, qc.kCGEventLeftMouseDragged + button * 2, (px, py), button
                ),
            )
            time.sleep(abs(drag.duration) / steps)
        qc.CGEventPost(
            qc.kCGHIDEventTap,
            qc.CGEventCreateMouseEvent(
                None, qc.kCGEventLeftMouseUp + button * 2,
                (drag.end_x, drag.end_y), button,
            ),
        )
        return f"Dragged from ({drag.start_x}, {drag.start_y}) to ({drag.end_x}, {drag.end_y})"

    def mouse_scroll(self, clicks: int, x: int | None, y: int | None) -> Any:
        qc = self._quartz("mouse.scroll")
        if isinstance(qc, Unavailable):
            return qc
        if not self._has_accessibility():
            return Unavailable("mouse.scroll", _ACCESSIBILITY, None).message()
        if x is not None and y is not None:
            qc.CGWarpMouseCursorPosition((x, y))
            time.sleep(0.05)
        event = qc.CGEventCreateScrollWheelEvent(None, qc.kCGScrollEventUnitLine, 1, int(clicks))
        qc.CGEventPost(qc.kCGHIDEventTap, event)
        return f"Scrolled {clicks} click(s)"

    # -- keyboard ----------------------------------------------------------

    def _keycode(self, name: str) -> int | None:
        """Quartz virtual keycode for a named key, or None if unknown."""
        qc = _QUARTZ.qc
        mapping = {
            "return": 36, "tab": 48, "space": 49, "delete": 51, "escape": 53,
            "forwarddelete": 117, "home": 115, "end": 119, "pageup": 116,
            "pagedown": 121, "left": 123, "right": 124, "down": 125, "up": 126,
        }
        if name in mapping:
            return mapping[name]
        if len(name) == 1 and name.isascii():
            # The US layout keycodes for printable ASCII: letters and digits
            # are the only range macOS reports through this table.
            letters = {
                "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7,
                "c": 8, "v": 9, "b": 11, "q": 12, "w": 13, "e": 14, "r": 15,
                "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22,
                "5": 23, "9": 25, "7": 26, "8": 28, "0": 29, "o": 31, "u": 32,
                "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
            }
            return letters.get(name.lower())
        if name.startswith("f") and name[1:].isdigit():
            f_keys = {
                1: 122, 2: 120, 3: 99, 4: 118, 5: 96, 6: 97, 7: 98, 8: 100,
                9: 101, 10: 109, 11: 103, 12: 111,
            }
            return f_keys.get(int(name[1:]))
        return None

    def type_text(self, text: str, use_clipboard: bool, press_enter: bool) -> Any:
        qc = self._quartz("keyboard.type")
        if isinstance(qc, Unavailable):
            return qc
        if not self._has_accessibility():
            return Unavailable("keyboard.type", _ACCESSIBILITY, None).message()
        # macOS types unicode directly, so there is no clipboard round trip and
        # no risk of clobbering what the user had copied.
        for char in text:
            for down in (True, False):
                event = qc.CGEventCreateKeyboardEvent(None, 0, down)
                qc.CGEventKeyboardSetUnicodeString(event, len(char), char)
                qc.CGEventPost(qc.kCGHIDEventTap, event)
        if press_enter:
            self.press_key("enter")
        return f"Typed {len(text)} chars"

    def press_key(self, key: str) -> Any:
        qc = self._quartz("keyboard.press")
        if isinstance(qc, Unavailable):
            return qc
        if not self._has_accessibility():
            return Unavailable("keyboard.press", _ACCESSIBILITY, None).message()
        parts = [p.strip().lower() for p in key.replace("-", "+").split("+") if p.strip()]
        if not parts:
            return "ERROR: no key given"
        mods = {
            "command": qc.kCGEventFlagMaskCommand,
            "cmd": qc.kCGEventFlagMaskCommand,
            "win": qc.kCGEventFlagMaskCommand,
            "ctrl": qc.kCGEventFlagMaskControl,
            "control": qc.kCGEventFlagMaskControl,
            "alt": qc.kCGEventFlagMaskAlternate,
            "option": qc.kCGEventFlagMaskAlternate,
            "shift": qc.kCGEventFlagMaskShift,
        }
        flags = 0
        while len(parts) > 1 and parts[0] in mods:
            flags |= mods[parts.pop(0)]
        name = _NAMED.get(parts[0], parts[0]) if parts else ""
        code = self._keycode(name)
        if code is None:
            return f"ERROR: unknown key {key!r}"
        for down in (True, False):
            event = qc.CGEventCreateKeyboardEvent(None, code, down)
            if flags:
                qc.CGEventSetFlags(event, flags)
            qc.CGEventPost(qc.kCGHIDEventTap, event)
        return f"Pressed {key}"

    # -- windows -----------------------------------------------------------

    def _window_records(self) -> list[dict[str, Any]]:
        """On-screen windows via CGWindowList.

        Titles come back as empty strings when Screen Recording is not
        granted. That is not an error: the window is still listed, which is
        what the tool promises, and the caller can see the title is missing.
        """
        qc = _QUARTZ.qc
        if qc is None:
            return []
        options = qc.kCGWindowListOptionOnScreenOnly | qc.kCGWindowListExcludeDesktopElements
        raw = qc.CGWindowListCopyWindowInfo(options, qc.kCGNullWindowID) or []
        out = []
        for item in raw:
            layer = item.get("kCGWindowLayer", 0)
            if layer != 0:
                continue  # menubar, dock, overlays
            out.append(
                {
                    "number": int(item.get("kCGWindowNumber", 0)),
                    "title": str(item.get("kCGWindowName", "") or ""),
                    "owner": str(item.get("kCGWindowOwnerName", "") or ""),
                    "bounds": item.get("kCGWindowBounds", {}),
                }
            )
        return out

    def list_windows(self) -> Sequence[Any] | Unavailable:
        qc = self._quartz("window.list")
        if isinstance(qc, Unavailable):
            return qc
        from .base import WindowInfo

        windows = []
        for record in self._window_records():
            title = record["title"] or record["owner"]
            if not title:
                continue
            windows.append(
                WindowInfo(handle=f"0x{record['number']:08X}", title=title, active=False)
            )
        return windows

    def _window_rect(self, needle: str) -> tuple[tuple[int, int, int, int], tuple[int, int]] | None:
        for record in self._window_records():
            title = record["title"] or record["owner"]
            if needle.lower() in title.lower():
                bounds = record["bounds"]
                x = int(bounds.get("X", 0))
                y = int(bounds.get("Y", 0))
                w = int(bounds.get("Width", 0))
                h = int(bounds.get("Height", 0))
                if w > 0 and h > 0:
                    return (x, y, w, h), (x, y)
        return None

    def find_window(self, title_filter: str) -> Any | None:
        windows = self.list_windows()
        if isinstance(windows, Unavailable):
            return None
        needle = title_filter.lower().strip()
        for win in windows:
            if needle in win.title.lower():
                return win
        return None

    def window_handle(self, win: Any) -> str:
        """The handle text `list_windows` prints."""
        return win.handle
