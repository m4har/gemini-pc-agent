"""Platform backends and the accessor tools use to reach them.

`current()` returns the backend for this host. Selection order:

  1. `AGENT_PLATFORM` environment variable ("windows", "macos", "linux"), which
     lets the test suite and the capability probes pin a backend.
  2. `sys.platform`.

Tools never import an OS library themselves; they call a method on the
backend and render the result, or the `UNAVAILABLE:` line the backend's
`Unavailable` result produces.
"""

from __future__ import annotations

import os
import sys

from .base import (
    BatteryState,
    MonitorBounds,
    MouseClick,
    MouseDrag,
    MousePosition,
    PlatformBackend,
    SystemMetrics,
    Unavailable,
    WindowInfo,
)

__all__ = [
    "BatteryState",
    "MonitorBounds",
    "MouseClick",
    "MouseDrag",
    "MousePosition",
    "PlatformBackend",
    "SystemMetrics",
    "Unavailable",
    "WindowInfo",
    "current",
    "platform_name",
    "reset",
]

_BACKEND: PlatformBackend | None = None


def platform_name() -> str:
    """The backend name this process should use."""
    override = os.environ.get("AGENT_PLATFORM", "").strip().lower()
    if override in {"windows", "macos", "linux"}:
        return override
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _build(name: str) -> PlatformBackend:
    if name == "windows":
        from . import windows

        return windows.Backend()
    if name == "macos":
        from . import macos

        return macos.Backend()
    from . import linux

    return linux.Backend()


def current() -> PlatformBackend:
    """The backend for this host, built once and cached."""
    global _BACKEND
    if _BACKEND is None:
        _BACKEND = _build(platform_name())
    return _BACKEND


def reset(backend: PlatformBackend | None = None) -> None:
    """Replace the cached backend. Tests pass a fake; production never calls this."""
    global _BACKEND
    _BACKEND = backend
