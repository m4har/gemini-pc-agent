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
                geometry = agent_platform.current().window_geometry_of(win)
                if isinstance(geometry, agent_platform.Unavailable):
                    return f"OK: window appeared: {win.title!r} (geometry unavailable: {geometry.reason})"
                return (
                    f"OK: window appeared: {win.title!r} "
                    f"(pos={geometry.x},{geometry.y} size={geometry.width}x{geometry.height})"
                )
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
        result = agent_platform.current().move_resize_window(win, x, y, width, height)
        if isinstance(result, agent_platform.Unavailable):
            return result.message()
        security.audit_log("resize_move_window", f"title={win.title!r} detail={result}")
        return result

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
        result = agent_platform.current().set_window_state(win, state)
        if isinstance(result, agent_platform.Unavailable):
            return result.message()
        security.audit_log("set_window_state", f"title={win.title!r} state={state}")
        return result
