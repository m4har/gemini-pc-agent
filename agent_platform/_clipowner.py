"""A clipboard owner that outlives the process that set the text.

X11 has no clipboard *server*: the owning window answers requests. A process
that sets the selection and exits leaves the clipboard empty, which is why
`xclip` forks a daemon and why a naive `tkinter` setter looks broken.

This module is that daemon, minus the dependency. `xclip`/`xsel` are used when
present (they are small and well understood); when they are not, this is the
fallback — one background process holding a hidden window that serves the
selection until the next set replaces it.

Run as `python -m agent_platform._clipowner <text>`; it exits on its own after
an idle limit so a crashed setter cannot leave a process behind forever.
"""

from __future__ import annotations

import sys
import time

# How long an owner keeps answering before giving up. Long enough for any
# realistic paste, short enough that a forgotten process does not accumulate.
IDLE_LIMIT_SECONDS = 60 * 60


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("usage: python -m agent_platform._clipowner <text>", file=sys.stderr)
        return 2
    text = argv[1]
    try:
        import tkinter
    except ImportError:
        print("tkinter is not available", file=sys.stderr)
        return 1

    try:
        root = tkinter.Tk()
    except tkinter.TclError as exc:
        print(f"cannot open a display: {exc}", file=sys.stderr)
        return 1

    root.withdraw()
    try:
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
    except tkinter.TclError as exc:
        print(f"cannot own the selection: {exc}", file=sys.stderr)
        return 1

    deadline = time.time() + IDLE_LIMIT_SECONDS
    try:
        while time.time() < deadline:
            root.update()
            time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        root.destroy()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
