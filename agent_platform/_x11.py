"""X11 desktop control, spoken directly to libX11 and libXtst via ctypes.

Why not a library: the repo is offline-first and pulls no new dependency for
what the system already ships. `python-xlib` and `pyautogui` would both be a
new install, and `pyautogui` is exactly the thing that dies with
`KeyError: 'DISPLAY'` on the hosts this backend exists for.

Every method here returns data or `Unavailable`; nothing raises for a missing
display. A host with no X server is a fact, not a crash.
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import (
    POINTER,
    byref,
    c_char_p,
    c_int,
    c_long,
    c_uint,
    c_ulong,
    c_void_p,
)
from pathlib import Path
from typing import Any, Sequence

from .base import MonitorBounds, MouseClick, MouseDrag, MousePosition, Unavailable

# Grab-buttons mask from X.h.
_ALL_PLANES = 0xFFFFFFFF
_Z_PIXMAP = 2

# XTest button numbers.
_BUTTONS = {"left": 1, "middle": 2, "right": 3}
_WHEEL_UP, _WHEEL_DOWN = 4, 5


class _XImage(ctypes.Structure):
    """The part of the XImage struct `capture` reads."""

    _fields_ = [
        ("width", c_int),
        ("height", c_int),
        ("xoffset", c_int),
        ("format", c_int),
        ("data", c_void_p),
        ("byte_order", c_int),
        ("bitmap_unit", c_int),
        ("bitmap_bit_order", c_int),
        ("bitmap_pad", c_int),
        ("depth", c_int),
        ("bytes_per_line", c_int),
        ("bits_per_pixel", c_int),
        ("red_mask", c_ulong),
        ("green_mask", c_ulong),
        ("blue_mask", c_ulong),
    ]


class _WindowAttributes(ctypes.Structure):
    """The complete XWindowAttributes struct.

    This must be exact and complete: Xlib writes the whole struct, so a short
    definition corrupts the heap behind it (and a wrong offset silently reads
    the wrong field, which is how `map_state` came back garbage).
    """

    _fields_ = [
        ("x", c_int),
        ("y", c_int),
        ("width", c_int),
        ("height", c_int),
        ("border_width", c_int),
        ("depth", c_int),
        ("visual", c_void_p),
        ("root", c_ulong),
        ("_class", c_int),
        ("bit_gravity", c_int),
        ("win_gravity", c_int),
        ("backing_store", c_int),
        ("backing_planes", c_ulong),
        ("backing_pixel", c_ulong),
        ("save_under", c_int),
        ("colormap", c_ulong),
        ("map_installed", c_int),
        ("map_state", c_int),
        ("all_event_masks", ctypes.c_long),
        ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", c_int),
        ("screen", c_void_p),
    ]


class _XRRMonitorInfo(ctypes.Structure):
    """One monitor from XRandR."""

    _fields_ = [
        ("name", c_ulong),
        ("primary", c_int),
        ("automatic", c_int),
        ("noutput", c_int),
        ("x", c_int),
        ("y", c_int),
        ("width", c_int),
        ("height", c_int),
        ("mwidth", c_int),
        ("mheight", c_int),
        ("outputs", c_void_p),
    ]


_IS_MAPPED = 2


class _Libs:
    """Lazily bound libX11 / libXtst, shared by every backend instance."""

    def __init__(self) -> None:
        self._x11: Any = None
        self._xtst: Any = None
        self._error: str | None = None

    @property
    def x11(self) -> Any:
        self._bind()
        return self._x11

    @property
    def xtst(self) -> Any:
        self._bind()
        return self._xtst

    @property
    def error(self) -> str | None:
        """Why binding failed, or None when both libraries loaded."""
        self._bind()
        return self._error

    def _bind(self) -> None:
        if self._x11 is not None or self._error is not None:
            return
        try:
            x11 = ctypes.CDLL("libX11.so.6")
        except OSError:
            try:
                x11 = ctypes.CDLL("libX11.so")
            except OSError as exc:
                self._error = f"libX11 is not installed ({exc})."
                return
        self._prototype_x11(x11)
        try:
            xtst = ctypes.CDLL("libXtst.so.6")
        except OSError:
            try:
                xtst = ctypes.CDLL("libXtst.so")
            except OSError:
                # Capture and window listing still work without XTest; only
                # synthetic input is lost, and that is reported per call.
                xtst = None
        if xtst is not None:
            self._prototype_xtst(xtst)
        self._x11 = x11
        self._xtst = xtst

    @staticmethod
    def _prototype_x11(x: Any) -> None:
        x.XOpenDisplay.restype = c_void_p
        x.XOpenDisplay.argtypes = [c_char_p]
        x.XCloseDisplay.argtypes = [c_void_p]
        x.XDefaultScreen.restype = c_int
        x.XDefaultScreen.argtypes = [c_void_p]
        x.XRootWindow.restype = c_ulong
        x.XRootWindow.argtypes = [c_void_p, c_int]
        x.XDisplayWidth.argtypes = [c_void_p, c_int]
        x.XDisplayHeight.argtypes = [c_void_p, c_int]
        x.XGetImage.restype = POINTER(_XImage)
        x.XGetImage.argtypes = [
            c_void_p,
            c_ulong,
            c_int,
            c_int,
            c_uint,
            c_uint,
            c_ulong,
            c_int,
        ]
        x.XDestroyImage.argtypes = [c_void_p]
        x.XDestroyImage.restype = c_int
        x.XFree.argtypes = [c_void_p]
        x.XFlush.argtypes = [c_void_p]
        x.XSync.argtypes = [c_void_p, c_int]
        x.XQueryPointer.argtypes = [
            c_void_p,
            c_ulong,
            POINTER(c_ulong),
            POINTER(c_ulong),
            POINTER(c_int),
            POINTER(c_int),
            POINTER(c_int),
            POINTER(c_int),
            POINTER(c_uint),
        ]
        x.XQueryTree.argtypes = [
            c_void_p,
            c_ulong,
            POINTER(c_ulong),
            POINTER(c_ulong),
            POINTER(POINTER(c_ulong)),
            POINTER(c_uint),
        ]
        x.XFetchName.argtypes = [c_void_p, c_ulong, POINTER(c_char_p)]
        x.XGetWindowAttributes.argtypes = [
            c_void_p,
            c_ulong,
            POINTER(_WindowAttributes),
        ]
        x.XGetWindowAttributes.restype = c_int
        x.XStringToKeysym.restype = c_ulong
        x.XStringToKeysym.argtypes = [c_char_p]
        x.XKeysymToKeycode.restype = ctypes.c_ubyte
        x.XKeysymToKeycode.argtypes = [c_void_p, c_ulong]
        x.XSetInputFocus.argtypes = [c_void_p, c_ulong, c_int, c_ulong]
        x.XRaiseWindow.argtypes = [c_void_p, c_ulong]

    @staticmethod
    def _prototype_xtst(t: Any) -> None:
        t.XTestFakeMotionEvent.argtypes = [c_void_p, c_int, c_int, c_int, c_ulong]
        t.XTestFakeButtonEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]
        t.XTestFakeKeyEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]


_LIBS = _Libs()


class X11Display:
    """An open X connection, or the honest reason there is none."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.display: Any = None
        self.screen = 0
        self.root = 0
        self.lost_reason: str | None = None

    @classmethod
    def open(cls, name: str) -> "X11Display":
        self = cls(name)
        if _LIBS.error:
            self.lost_reason = _LIBS.error
            return self
        if not name:
            self.lost_reason = "DISPLAY is not set, so there is no X11 session."
            return self
        handle = _LIBS.x11.XOpenDisplay(name.encode("utf-8"))
        if not handle:
            self.lost_reason = (
                f"Cannot open X display {name!r}; the X server is unreachable."
            )
            return self
        self.display = handle
        self.screen = _LIBS.x11.XDefaultScreen(handle)
        self.root = _LIBS.x11.XRootWindow(handle, self.screen)
        return self

    def __bool__(self) -> bool:
        return self.display is not None

    def unavailable(self, capability: str, remediation: str | None) -> Unavailable:
        """The refusal for a call that needs this connection."""
        return Unavailable(capability, self.lost_reason or "No X11 display.", remediation)

    def sync(self) -> None:
        """Wait until the server has processed everything we sent.

        `XFlush` only pushes bytes onto the socket. The desktop calls here close
        their connection immediately afterwards, so without a round trip the
        motion/key request is discarded with the socket and nothing moves.
        """
        _LIBS.x11.XSync(self.display, 0)

    def close(self) -> None:
        if self.display:
            _LIBS.x11.XCloseDisplay(self.display)
            self.display = None

    # -- geometry ----------------------------------------------------------

    def screen_size(self) -> tuple[int, int]:
        w = _LIBS.x11.XDisplayWidth(self.display, self.screen)
        h = _LIBS.x11.XDisplayHeight(self.display, self.screen)
        return int(w), int(h)

    def monitors(self) -> list[MonitorBounds]:
        """Every connected monitor via XRandR, or the single root window."""
        try:
            randr = ctypes.CDLL("libXrandr.so.2")
        except OSError:
            try:
                randr = ctypes.CDLL("libXrandr.so")
            except OSError:
                w, h = self.screen_size()
                return [MonitorBounds(0, 0, w, h)]
        randr.XRRGetMonitors.restype = POINTER(_XRRMonitorInfo)
        randr.XRRGetMonitors.argtypes = [c_void_p, c_ulong, c_int, POINTER(c_int)]
        randr.XRRFreeMonitors.argtypes = [POINTER(_XRRMonitorInfo)]
        count = c_int()
        ptr = randr.XRRGetMonitors(self.display, self.root, 1, byref(count))
        if not ptr or count.value <= 0:
            w, h = self.screen_size()
            return [MonitorBounds(0, 0, w, h)]
        try:
            return [
                MonitorBounds(
                    m.x, m.y, m.x + m.width, m.y + m.height
                )
                for m in (ptr[i] for i in range(count.value))
                if m.width > 0 and m.height > 0
            ] or [MonitorBounds(0, 0, *self.screen_size())]
        finally:
            randr.XRRFreeMonitors(ptr)

    # -- capture -----------------------------------------------------------

    def grab(self, x: int, y: int, w: int, h: int) -> Any:
        """A PIL image of that rectangle, plus its screen origin."""
        from PIL import Image

        w, h = max(1, int(w)), max(1, int(h))
        raw_ptr = _LIBS.x11.XGetImage(
            self.display, self.root, int(x), int(y), w, h, _ALL_PLANES, _Z_PIXMAP
        )
        if not raw_ptr:
            raise RuntimeError(f"XGetImage failed for {w}x{h} at {x},{y}")
        try:
            img = raw_ptr.contents
            data = ctypes.string_at(img.data, img.bytes_per_line * img.height)
            size = (img.width, img.height)
        finally:
            _LIBS.x11.XDestroyImage(ctypes.cast(raw_ptr, c_void_p))
        pil = Image.frombytes("RGB", size, data, "raw", self._raw_mode())
        return pil, (int(x), int(y))

    def _raw_mode(self) -> str:
        """PIL raw mode string for the pixels X11 hands back.

        X sends the pixels in the server's byte order. For the ordinary
        24/32-bit TrueColor visual that is `BGRX` on little-endian hosts and
        `XRGB` on big-endian ones.
        """
        return "BGRX" if _HLITTLE else "XRGB"

    # -- pointer -----------------------------------------------------------

    def pointer(self) -> tuple[int, int]:
        root_ret = c_ulong()
        child_ret = c_ulong()
        rx, ry = c_int(), c_int()
        wx, wy = c_int(), c_int()
        mask = c_uint()
        _LIBS.x11.XQueryPointer(
            self.display,
            self.root,
            byref(root_ret),
            byref(child_ret),
            byref(rx),
            byref(ry),
            byref(wx),
            byref(wy),
            byref(mask),
        )
        return int(rx.value), int(ry.value)

    def move_pointer(self, x: int, y: int) -> None:
        self._require_xtst("mouse.move")
        _LIBS.xtst.XTestFakeMotionEvent(self.display, -1, int(x), int(y), 0)
        self.sync()

    def click(self, button: str, count: int, interval: float) -> None:
        self._require_xtst("mouse.click")
        code = _BUTTONS.get(button, 1)
        for i in range(max(1, count)):
            _LIBS.xtst.XTestFakeButtonEvent(self.display, code, 1, 0)
            _LIBS.xtst.XTestFakeButtonEvent(self.display, code, 0, 0)
            self.sync()
            if i + 1 < count:
                time.sleep(interval)

    def scroll(self, clicks: int) -> None:
        self._require_xtst("mouse.scroll")
        code = _WHEEL_UP if clicks > 0 else _WHEEL_DOWN
        for _ in range(abs(int(clicks))):
            _LIBS.xtst.XTestFakeButtonEvent(self.display, code, 1, 0)
            _LIBS.xtst.XTestFakeButtonEvent(self.display, code, 0, 0)
        self.sync()

    def drag(self, drag: MouseDrag) -> None:
        self._require_xtst("mouse.drag")
        code = _BUTTONS.get(drag.button, 1)
        self.move_pointer(drag.start_x, drag.start_y)
        _LIBS.xtst.XTestFakeButtonEvent(self.display, code, 1, 0)
        self.sync()
        steps = max(1, int(abs(drag.duration) * 60))
        for step in range(1, steps + 1):
            ratio = step / steps
            x = drag.start_x + (drag.end_x - drag.start_x) * ratio
            y = drag.start_y + (drag.end_y - drag.start_y) * ratio
            _LIBS.xtst.XTestFakeMotionEvent(
                self.display, -1, int(round(x)), int(round(y)), 0
            )
            self.sync()
            time.sleep(abs(drag.duration) / steps)
        _LIBS.xtst.XTestFakeButtonEvent(self.display, code, 0, 0)
        self.sync()

    def _require_xtst(self, capability: str) -> None:
        if _LIBS.xtst is None:
            raise _NoXTest(capability)

    # -- keyboard ----------------------------------------------------------

    def keycode(self, keysym_name: str) -> int | None:
        """The keycode for an X keysym name like `Return` or `a`."""
        keysym = _LIBS.x11.XStringToKeysym(keysym_name.encode("utf-8"))
        if not keysym:
            return None
        code = _LIBS.x11.XKeysymToKeycode(self.display, keysym)
        return int(code) or None

    def tap(self, code: int, modifier: int | None = None) -> None:
        """Press and release a keycode, optionally while holding a modifier."""
        self._require_xtst("keyboard.press")
        if modifier:
            _LIBS.xtst.XTestFakeKeyEvent(self.display, modifier, 1, 0)
        _LIBS.xtst.XTestFakeKeyEvent(self.display, code, 1, 0)
        _LIBS.xtst.XTestFakeKeyEvent(self.display, code, 0, 0)
        if modifier:
            _LIBS.xtst.XTestFakeKeyEvent(self.display, modifier, 0, 0)
        self.sync()

    # -- windows -----------------------------------------------------------

    def _children(self) -> list[int]:
        root_ret = c_ulong()
        parent_ret = c_ulong()
        kids = POINTER(c_ulong)()
        count = c_uint()
        if not _LIBS.x11.XQueryTree(
            self.display, self.root, byref(root_ret), byref(parent_ret), byref(kids), byref(count)
        ):
            return []
        try:
            return [int(kids[i]) for i in range(count.value)]
        finally:
            if kids:
                _LIBS.x11.XFree(kids)

    def window_title(self, wid: int) -> str:
        """The window's name, or empty when it withholds one."""
        name = c_char_p()
        if _LIBS.x11.XFetchName(self.display, wid, byref(name)) and name.value:
            try:
                return name.value.decode("utf-8", "replace")
            finally:
                _LIBS.x11.XFree(ctypes.cast(name, c_void_p))
        return ""

    def window_geometry(self, wid: int) -> tuple[int, int, int, int] | None:
        attrs = _WindowAttributes()
        if not _LIBS.x11.XGetWindowAttributes(self.display, wid, byref(attrs)):
            return None
        return attrs.x, attrs.y, attrs.width, attrs.height

    def window_is_mapped(self, wid: int) -> bool:
        attrs = _WindowAttributes()
        if not _LIBS.x11.XGetWindowAttributes(self.display, wid, byref(attrs)):
            return False
        return attrs.map_state == _IS_MAPPED

    def windows(self) -> list[tuple[int, str]]:
        """Every mapped top-level window, with its title (possibly empty)."""
        out: list[tuple[int, str]] = []
        for wid in self._children():
            if self.window_is_mapped(wid):
                out.append((wid, self.window_title(wid)))
        return out

    def raise_window(self, wid: int) -> None:
        _LIBS.x11.XRaiseWindow(self.display, wid)
        _LIBS.x11.XSetInputFocus(self.display, wid, 1, 0)  # RevertToParent
        self.sync()

    def move_resize_window(
        self, wid: int, x: int | None, y: int | None, width: int | None, height: int | None
    ) -> bool:
        """Move and/or resize a window in one round trip.

        Dimensions left as None are read back and preserved, so a move does not
        silently resize and a resize does not silently move.
        """
        geometry = self.window_geometry(wid)
        if geometry is None:
            return False
        cur_x, cur_y, cur_w, cur_h = geometry
        new_x = cur_x if x is None else int(x)
        new_y = cur_y if y is None else int(y)
        new_w = max(1, cur_w if width is None else int(width))
        new_h = max(1, cur_h if height is None else int(height))
        _LIBS.x11.XMoveResizeWindow(self.display, wid, new_x, new_y, new_w, new_h)
        self.sync()
        return True

    def iconify_window(self, wid: int) -> bool:
        """Minimise (map state Iconic) -- the X equivalent of minimise."""
        return bool(_LIBS.x11.XIconifyWindow(self.display, wid, _LIBS.x11.XDefaultScreen(self.display)))

    def window_state(self, wid: int) -> str:
        """`minimized`, `maximized`, or `normal`, from EWMH where supported."""
        state = self._ewmh_state(wid)
        if "HIDDEN" in state or "ICONIC" in state:
            return "minimized"
        vertical = any(s in state for s in ("MAXIMIZED_VERT", "MAXIMIZED"))
        horizontal = any(s in state for s in ("MAXIMIZED_HORZ", "MAXIMIZED"))
        if vertical and horizontal:
            return "maximized"
        return "normal"

    def _atom(self, name: str) -> int:
        return int(_LIBS.x11.XInternAtom(self.display, name.encode("ascii"), 0))

    def _ewmh_state(self, wid: int) -> list[str]:
        """The window's `_NET_WM_STATE` atom names, best effort.

        Not every window manager maintains it; a plain Xvfb session has no WM
        at all, so an empty list is a normal answer rather than a failure.
        """
        net_wm_state = self._atom("_NET_WM_STATE")
        atom_type = self._atom("ATOM")
        actual_type = c_ulong()
        actual_format = c_int()
        nitems = c_ulong()
        bytes_after = c_ulong()
        data = POINTER(c_ulong)()
        status = _LIBS.x11.XGetWindowProperty(
            self.display,
            wid,
            net_wm_state,
            0,
            32,
            0,
            atom_type,
            byref(actual_type),
            byref(actual_format),
            byref(nitems),
            byref(bytes_after),
            byref(data),
        )
        if status != 0 or not data:
            return []
        try:
            names: list[str] = []
            for index in range(int(nitems.value)):
                atom = int(data[index])
                got = c_char_p()
                if _LIBS.x11.XGetAtomName(self.display, atom, byref(got)) and got.value:
                    names.append(got.value.decode("ascii", "replace"))
                    _LIBS.x11.XFree(ctypes.cast(got, c_void_p))
            return names
        finally:
            _LIBS.x11.XFree(data)

    def set_window_state(self, wid: int, state: str) -> bool:
        """Ask the window manager to maximize, restore, or minimise a window."""
        root = self.root
        net_wm_state = self._atom("_NET_WM_STATE")
        maximized_v = self._atom("_NET_WM_STATE_MAXIMIZED_VERT")
        maximized_h = self._atom("_NET_WM_STATE_MAXIMIZED_HORZ")
        if state == "minimize":
            return self.iconify_window(wid)
        if state in ("maximize", "restore"):
            event = (c_long * 33)()  # XEvent is a 24-long union; 33 longs is safe.
            event[0] = _CLIENT_MESSAGE
            event[1] = 0          # serial
            event[2] = 1          # send_event
            event[3] = _CLIENT_MESSAGE
            event[4] = wid        # window
            event[5] = net_wm_state
            event[6] = 32         # format
            # data.l[0]: 0 = remove, 1 = add. data.l[1..2]: the two state atoms.
            event[7] = 0 if state == "restore" else 1
            event[8] = maximized_v
            event[9] = maximized_h
            event[10] = 1         # source indication: application
            event[11] = 0
            mask = _SUBSTRUCTURE_REDIRECT | _SUBSTRUCTURE_NOTIFY
            _LIBS.x11.XSendEvent(self.display, root, 0, mask, event)
            self.sync()
            return True
        return False

    def close_window(self, wid: int) -> bool:
        """Ask the window's owner to close it via `_NET_CLOSE_WINDOW`.

        This is the polite path: a window manager relays it to the
        application, which may still prompt about unsaved work. Killing the
        client would be a different tool.
        """
        net_close = self._atom("_NET_CLOSE_WINDOW")
        event = (c_long * 33)()
        event[0] = _CLIENT_MESSAGE
        event[1] = 0
        event[2] = 1
        event[3] = _CLIENT_MESSAGE
        event[4] = wid
        event[5] = net_close
        event[6] = 32
        event[7] = 0  # no timestamp; the WM may substitute one
        event[8] = 1  # source indication: application
        _LIBS.x11.XSendEvent(
            self.display, self.root, 0, _SUBSTRUCTURE_REDIRECT | _SUBSTRUCTURE_NOTIFY, event
        )
        self.sync()
        return True

    def active_window(self) -> int | None:
        """The window holding input focus, as a top-level id if possible."""
        focus = c_ulong()
        revert = c_int()
        _LIBS.x11.XGetInputFocus(self.display, byref(focus), byref(revert))
        wid = int(focus.value)
        if not wid:
            return None
        # Focus often lands on a child; walk up to something in the top level.
        top_levels = set(self._children())
        if wid in top_levels:
            return wid
        for wid_candidate in top_levels:
            if self.window_is_mapped(wid_candidate) and wid_candidate == wid:
                return wid
        return wid


# X11 constants used by the window-management helpers.
_CLIENT_MESSAGE = 33
_SUBSTRUCTURE_NOTIFY = 1 << 19
_SUBSTRUCTURE_REDIRECT = 1 << 20


class _NoXTest(RuntimeError):
    """libXtst is missing, so synthetic input cannot be injected."""


def _host_little_endian() -> bool:
    import sys

    return sys.byteorder == "little"


_HLITTLE = _host_little_endian()
