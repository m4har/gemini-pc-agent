"""Capability probing: what this host can and cannot do, and why.

T13 fills in the real probes. Until then every capability reports
`unsupported` with a reason, so the tools say `UNAVAILABLE:` rather than
pretending to work.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .base import Unavailable


class State(str, Enum):
    """Why a capability is or is not usable."""

    AVAILABLE = "available"
    NEEDS_GRANT = "needs-grant"
    NEEDS_PACKAGE = "needs-package"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True)
class Capability:
    """One capability's state plus the reason and what would change it."""

    name: str
    state: State
    reason: str = ""
    remediation: str | None = None

    def unavailable(self) -> Unavailable | None:
        """The `Unavailable` this capability produces, or None when available."""
        if self.state is State.AVAILABLE:
            return None
        return Unavailable(self.name, self.reason or self.state.value, self.remediation)


def probe(name: str) -> Capability:
    """Placeholder probe. T13 replaces this with per-capability checks."""
    return Capability(
        name=name,
        state=State.UNSUPPORTED,
        reason=f"{name} is not implemented on this platform yet.",
    )
