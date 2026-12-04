"""Power, battery, audio volume, and lock-screen tools (F-404)."""

from __future__ import annotations

from typing import Literal

from mcp.types import ToolAnnotations

import agent_platform
import security

RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
RW = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)


def _render(result):
    """Backend result to tool line: Unavailable becomes UNAVAILABLE:."""
    if isinstance(result, agent_platform.Unavailable):
        return result.message()
    return result


def register(mcp) -> None:
    @mcp.tool(annotations=RW, structured_output=False)
    def prevent_sleep(enabled: bool = True, keep_display_on: bool = False) -> str:
        """Prevent (or re-allow) the PC from going to sleep during long-running tasks."""
        result = agent_platform.current().prevent_sleep(enabled, keep_display_on)
        security.audit_log("prevent_sleep", f"enabled={enabled} display={keep_display_on}")
        return _render(result)

    @mcp.tool(annotations=RO, structured_output=False)
    def get_battery_info() -> str:
        """Get laptop battery percentage, AC power status, and battery-saver state."""
        state = agent_platform.current().battery_state()
        if isinstance(state, agent_platform.Unavailable):
            return state.message()
        return (
            f"power: {state.power}\n"
            f"battery: {state.percent}\n"
            f"remaining: {state.remaining}\n"
            f"battery_saver: {state.saver}"
        )

    @mcp.tool(annotations=RW, structured_output=False)
    def set_volume(action: Literal["up", "down", "mute"], steps: int = 5) -> str:
        """Control master audio volume (up, down, or toggle mute)."""
        result = agent_platform.current().set_volume(action, steps)
        security.audit_log("set_volume", f"action={action} steps={steps}")
        return _render(result)

    @mcp.tool(annotations=RW, structured_output=False)
    def lock_screen() -> str:
        """Lock the desktop session immediately."""
        security.audit_log("lock_screen", "lock")
        return _render(agent_platform.current().lock_screen())
