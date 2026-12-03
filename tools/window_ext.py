"""Smart Wait & Advanced Window Management tools (F-410)."""

from __future__ import annotations

import time
from typing import Literal

from mcp.types import ToolAnnotations

import agent_platform
import security

RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
RW = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)


def _find_window(title_filter: str):
    return agent_platform.current().find_window(title_filter)


def register(mcp) -> None:
    @mcp.tool(annotations=RO, structured_output=False)
    def wait_for_window(title_filter: str, timeout: int = 15) -> str:
        """Wait until a window whose title contains `title_filter` appears (avoids polling screenshots)."""
        timeout = max(1, min(int(timeout), 120))
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                win = _find_window(title_filter)
            except RuntimeError as exc:
                return f"UNAVAILABLE: {exc}"
            if win is not None:
                return f"OK: window appeared: {win.title!r} (pos={win.left},{win.top} size={win.width}x{win.height})"
            time.sleep(0.4)
        return f"TIMEOUT: no window matching {title_filter!r} appeared within {timeout}s"

    @mcp.tool(annotations=RO, structured_output=False)
    def sleep_seconds(seconds: float = 1.0) -> str:
        """Pause execution for a controlled duration (0.1 to 30 seconds) to let UI transitions finish."""
        dur = max(0.1, min(float(seconds), 30.0))
        time.sleep(dur)
        return f"OK: slept {dur:.2f}s"

    @mcp.tool(annotations=RW, structured_output=False)
    def resize_move_window(
        title_filter: str,
        x: int | None = None,
        y: int | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> str:
        """Move and/or resize a top-level window matching `title_filter`."""
        try:
            win = _find_window(title_filter)
        except RuntimeError as exc:
            return f"UNAVAILABLE: {exc}"
        if not win:
            return f"ERROR: no window matching {title_filter!r}"
        try:
            if win.isMinimized or win.isMaximized:
                win.restore()
            if x is not None or y is not None:
                win.moveTo(int(x if x is not None else win.left), int(y if y is not None else win.top))
            if width is not None or height is not None:
                win.resizeTo(int(width if width is not None else win.width), int(height if height is not None else win.height))
            security.audit_log("resize_move_window", f"title={win.title!r} pos=({win.left},{win.top}) size={win.width}x{win.height}")
            return f"OK: {win.title!r} -> pos=({win.left},{win.top}) size={win.width}x{win.height}"
        except Exception as exc:
            return f"ERROR: {exc}"

    @mcp.tool(annotations=RW, structured_output=False)
    def set_window_state(
        title_filter: str,
        state: Literal["minimize", "maximize", "restore", "snap_left", "snap_right"],
    ) -> str:
        """Change a window's state: minimize, maximize, restore, snap_left, or snap_right."""
        try:
            win = _find_window(title_filter)
        except RuntimeError as exc:
            return f"UNAVAILABLE: {exc}"
        if not win:
            return f"ERROR: no window matching {title_filter!r}"
        try:
            size = agent_platform.current().screen_size()
            if isinstance(size, agent_platform.Unavailable):
                return size.message()
            w, h = size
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
            security.audit_log("set_window_state", f"title={win.title!r} state={state}")
            return f"OK: set {win.title!r} -> {state}"
        except Exception as exc:
            return f"ERROR: {exc}"
