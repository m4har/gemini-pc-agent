"""Lazy accessors for the GUI-only libraries.

`pyautogui` opens a display connection at import time, so on a headless or
Wayland-only host it dies with `KeyError: 'DISPLAY'`. `pygetwindow` has no
POSIX backend and raises `NotImplementedError` on Linux. Either import at
module scope aborts the process before a single tool is registered, which
makes the whole server unusable on a machine where only the GUI tools are
missing.

Import them on first use instead: the server boots everywhere, and a GUI tool
that genuinely needs one fails with a readable message naming the library.
"""

from __future__ import annotations

import importlib
from types import ModuleType

_CACHE: dict[str, ModuleType] = {}


def _load(module: str) -> ModuleType:
    cached = _CACHE.get(module)
    if cached is not None:
        return cached
    try:
        mod = importlib.import_module(module)
    except Exception as exc:  # missing package, or no display to connect to
        raise RuntimeError(
            f"GUI library {module!r} is not usable on this host "
            f"({type(exc).__name__}: {exc}). GUI tools need it installed and a "
            f"desktop session; every other tool works without it."
        ) from exc
    if module == "pyautogui":
        # Global safety/pacing defaults the server has always applied.
        mod.FAILSAFE = False
        mod.PAUSE = 0.05
    _CACHE[module] = mod
    return mod


def pyautogui() -> ModuleType:
    """Return the `pyautogui` module, imported on first call."""
    return _load("pyautogui")


def pygetwindow() -> ModuleType:
    """Return the `pygetwindow` module, imported on first call."""
    return _load("pygetwindow")
