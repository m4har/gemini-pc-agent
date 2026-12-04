"""pytest fixtures and markers for the platform seam.

The `backend` fixture swaps in a recording fake for the duration of a test and
restores whatever backend the host had, so tests that exercise tools never
touch the real OS.

Platform-specific tests are marked `windows`, `macos` or `linux`; a test marked
for another host is skipped rather than failed.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "tests"))

import agent_platform  # noqa: E402
from fake_backend import FakeBackend  # noqa: E402


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "windows: runs only on Windows")
    config.addinivalue_line("markers", "macos: runs only on macOS")
    config.addinivalue_line("markers", "linux: runs only on Linux")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    host = f"__{sys.platform}__"
    actual = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    for item in items:
        for name in ("windows", "macos", "linux"):
            if item.get_closest_marker(name) and name != actual:
                item.add_marker(pytest.mark.skip(reason=f"{name}-only test on {actual}"))


@pytest.fixture
def backend() -> FakeBackend:
    """A recording fake backend, installed as the current platform."""
    previous = agent_platform._BACKEND
    fake = FakeBackend()
    agent_platform.reset(fake)
    try:
        yield fake
    finally:
        agent_platform.reset(previous)
