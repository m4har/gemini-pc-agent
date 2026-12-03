"""macOS backend.

Only what is genuinely Mac-specific lives here. Everything else is inherited
from `_posix.PosixBackend`, which reports it unavailable until the ticket that
owns it lands.
"""

from __future__ import annotations

from ._posix import PosixBackend


class Backend(PosixBackend):
    """macOS. Capabilities land here as their tickets land."""

    name = "macos"
