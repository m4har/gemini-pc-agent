"""Capability probing: what this host can and cannot do, and why.

The point of this module is honesty at the surface. A tool that cannot work
should say so *before* the user asks it to, with the reason and the thing that
would fix it — not fail halfway through and not pretend to succeed.

Every probe here is cheap and side-effect free: it answers "could this work",
never "let me try it". That is why `power.lock` checks for a locker binary
instead of locking the screen to see whether it works.

The backend owns the platform knowledge; this module owns the vocabulary and
the aggregation.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Sequence

from .base import Unavailable


class State(str, Enum):
    """Why a capability is or is not usable."""

    AVAILABLE = "available"
    NEEDS_GRANT = "needs-grant"
    NEEDS_PACKAGE = "needs-package"
    UNSUPPORTED = "unsupported"


# Ordered so a report reads from "works" to "cannot work here at all".
_STATE_ORDER = (State.AVAILABLE, State.NEEDS_GRANT, State.NEEDS_PACKAGE, State.UNSUPPORTED)


# The canonical names, in the order a report should list them. This list is the
# contract: `status.sh`, `/api/platform` and the tests all read it, so adding a
# capability here is what makes it observable.
CAPABILITIES: tuple[str, ...] = (
    "screen.capture",
    "screen.monitors",
    "mouse.move",
    "mouse.click",
    "mouse.drag",
    "mouse.scroll",
    "keyboard.type",
    "keyboard.press",
    "window.list",
    "window.focus",
    "window.close",
    "window.geometry",
    "window.state",
    "clipboard.get",
    "clipboard.set",
    "clipboard.image",
    "system.metrics",
    "power.battery",
    "power.prevent_sleep",
    "power.volume",
    "power.lock",
    "notification.desktop",
    "autostart",
)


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

    def as_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "state": self.state.value,
            "reason": self.reason,
            "remediation": self.remediation,
        }

    def line(self) -> str:
        """One report row: `name  state  reason`."""
        row = f"{self.name:<22} {self.state.value:<14} {self.reason}"
        if self.remediation:
            row += f"  ->  {self.remediation}"
        return row.rstrip()


def _unsupported(name: str, reason: str, remediation: str | None = None) -> Capability:
    return Capability(name, State.UNSUPPORTED, reason, remediation)


def _probe_map(backend: object | None = None) -> dict[str, Capability]:
    """Whatever the active backend knows, keyed by capability name.

    A backend that predates this module (or a test double) simply has no
    `capability_probes`, and every capability then reports `unsupported` with a
    truthful reason rather than a guessed one.
    """
    if backend is None:
        import agent_platform

        try:
            backend = agent_platform.current()
        except Exception as exc:  # backend selection failed; say so, do not crash
            return dict.fromkeys(
                CAPABILITIES,
                _unsupported("backend", f"The platform backend could not be selected: {exc}"),
            )
    probe_fn = getattr(backend, "capability_probes", None)
    if probe_fn is None:
        return {}
    try:
        raw = probe_fn()
    except Exception as exc:
        return dict.fromkeys(
            CAPABILITIES,
            _unsupported("probe", f"Capability probing failed: {exc}"),
        )
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, Capability)}


def probe(name: str, backend: object | None = None) -> Capability:
    """One capability's state on this host."""
    known = _probe_map(backend)
    found = known.get(name)
    if found is not None:
        return found
    return _unsupported(
        name,
        f"{name} is not implemented on this platform yet.",
        "Nothing installs it; the platform backend has to grow it.",
    )


def report(backend: object | None = None, names: Iterable[str] | None = None) -> list[Capability]:
    """Every capability, in canonical order, with what this host says about it."""
    wanted = tuple(names) if names is not None else CAPABILITIES
    known = _probe_map(backend)
    out: list[Capability] = []
    for name in wanted:
        found = known.get(name)
        if found is not None:
            out.append(found)
        else:
            out.append(
                _unsupported(name, f"{name} is not implemented on this platform yet.")
            )
    return out


def summary(caps: Sequence[Capability]) -> dict[str, int]:
    """Counts per state, with every state present so callers can rely on the keys."""
    counts = Counter(cap.state for cap in caps)
    return {state.value: counts.get(state, 0) for state in _STATE_ORDER}


def unavailable_capabilities(caps: Sequence[Capability]) -> list[Capability]:
    """The ones that would answer `UNAVAILABLE:`, i.e. everything not available."""
    return [cap for cap in caps if cap.state is not State.AVAILABLE]


def render(caps: Sequence[Capability]) -> str:
    """The plain-text block `status.sh` and `get_system_info` print."""
    counts = summary(caps)
    headline = "  ".join(f"{value} {key}" for key, value in counts.items())
    rows = [cap.line() for cap in caps]
    return "\n".join([headline, "", *rows])
