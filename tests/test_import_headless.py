"""The server module must import on a host with no display attached.

Importing the module used to pull in `pyautogui` at module scope, which opens a
display connection and dies with `KeyError: 'DISPLAY'` on a headless POSIX box —
before a single tool was registered. This checks the import in a clean
interpreter with `DISPLAY` removed.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def main() -> int:
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    env["PYTHONPATH"] = str(BASE_DIR)

    proc = subprocess.run(
        [sys.executable, "-c", "import server; print(len(server.mcp._tool_manager.list_tools()))"],
        cwd=BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
    )

    if proc.returncode != 0:
        print(f"FAIL: importing server without a display exited {proc.returncode}")
        print(proc.stderr.strip())
        return 1

    count = int(proc.stdout.strip().splitlines()[-1])
    if count <= 0:
        print(f"FAIL: server imported but registered {count} tools")
        return 1

    print(f"PASS: imported server with no DISPLAY, {count} tools registered")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
