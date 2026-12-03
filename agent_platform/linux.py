"""Linux backend.

Only what is genuinely Linux-specific lives here. Everything else is inherited
from `_posix.PosixBackend`.
"""

from __future__ import annotations

from ._posix import PosixBackend


class Backend(PosixBackend):
    """Linux. X11/Wayland specifics land here as their tickets land."""

    name = "linux"
