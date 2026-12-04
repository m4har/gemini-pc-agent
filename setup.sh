#!/usr/bin/env bash
# =============================================================================
#  Gemini PC Agent - one-time setup (macOS and Linux)
#
#  Creates .venv, installs the shared requirements plus this platform's
#  extras, and reports anything it had to skip. Safe to re-run: it never
#  deletes an existing venv, and it never overwrites config.json.
#
#     ./setup.sh              # normal setup
#     ./setup.sh --reinstall  # recreate the venv from scratch
# =============================================================================

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$ROOT"

REINSTALL=0
for arg in "$@"; do
    case "$arg" in
        --reinstall) REINSTALL=1 ;;
        -h|--help) sed -n '3,12p' "${BASH_SOURCE[0]}" | sed 's/^#  \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $arg" >&2; exit 2 ;;
    esac
done

case "$(uname -s)" in
    Darwin) PLATFORM="macos" ;;
    Linux) PLATFORM="linux" ;;
    *) echo "Unsupported platform: $(uname -s). This script covers macOS and Linux." >&2; exit 1 ;;
esac

echo "==> Setting up Gemini PC Agent for $PLATFORM"

# ---------------------------------------------------------------------------
#  1. Python
# ---------------------------------------------------------------------------
PYTHON_BIN="${PYTHON:-}"
if [ -z "$PYTHON_BIN" ]; then
    for candidate in python3.13 python3.12 python3.11 python3.10 python3 python; do
        if command -v "$candidate" >/dev/null 2>&1; then PYTHON_BIN="$candidate"; break; fi
    done
fi
if [ -z "$PYTHON_BIN" ]; then
    echo "No Python 3.10+ found." >&2
    echo "  macOS: brew install python@3.12" >&2
    echo "  Linux: sudo apt install python3 python3-venv   (or dnf install python3)" >&2
    exit 1
fi

PY_VERSION="$("$PYTHON_BIN" - <<'PY'
import sys
print(f"{sys.version_info.major}.{sys.version_info.minor}")
PY
)"
echo "    python: $PYTHON_BIN ($PY_VERSION)"
case "$PY_VERSION" in
    3.1[0-9]|3.[2-9][0-9]) ;;
    *) echo "Python 3.10 or newer is required, found $PY_VERSION." >&2; exit 1 ;;
esac

# ---------------------------------------------------------------------------
#  2. Virtualenv
# ---------------------------------------------------------------------------
if [ "$REINSTALL" = "1" ] && [ -d .venv ]; then
    echo "==> Removing the existing venv (--reinstall)"
    rm -rf .venv
fi

if [ ! -d .venv ]; then
    echo "==> Creating .venv"
    if ! "$PYTHON_BIN" -m venv .venv; then
        echo "Could not create the venv." >&2
        echo "  On Debian/Ubuntu you may need: sudo apt install python3-venv" >&2
        exit 1
    fi
else
    echo "==> Reusing the existing .venv"
fi

VENV_PY=".venv/bin/python"
if [ ! -x "$VENV_PY" ]; then
    echo ".venv/bin/python is missing; delete .venv and re-run." >&2
    exit 1
fi

echo "==> Upgrading pip"
"$VENV_PY" -m pip install --quiet --upgrade pip setuptools wheel

# ---------------------------------------------------------------------------
#  3. Requirements, one file at a time so a failure is attributable
# ---------------------------------------------------------------------------
SKIPPED=0
install_requirements() {
    local file="$1"
    if [ ! -f "$file" ]; then
        echo "    skip: $file (not present)"
        SKIPPED=1
        return 0
    fi
    echo "    installing $file"
    if ! "$VENV_PY" -m pip install --quiet -r "$file"; then
        echo "    WARNING: $file did not install cleanly; continuing." >&2
        SKIPPED=1
    fi
}

echo "==> Installing dependencies"
install_requirements requirements.txt
install_requirements "requirements-${PLATFORM}.txt"

# ---------------------------------------------------------------------------
#  4. Platform extras that pip cannot always supply
# ---------------------------------------------------------------------------
echo "==> Checking platform tools"
missing=()
need() {
    if ! command -v "$1" >/dev/null 2>&1; then missing+=("$2"); fi
}

if [ "$PLATFORM" = "linux" ]; then
    need notify-send "libnotify (notify-send): desktop notifications"
    need systemd-inhibit "systemd: keeping the machine awake"
    need wpctl "PipeWire/WirePlumber or alsa-utils: volume control"
    # A clipboard CLI is optional: the agent falls back to Tk and its own
    # selection owner, but xclip keeps paste working after the agent exits.
    command -v xclip >/dev/null 2>&1 || command -v xsel >/dev/null 2>&1 || \
        command -v wl-copy >/dev/null 2>&1 || \
        missing+=("xclip or wl-clipboard: clipboard text that survives the agent")
else
    need osascript "osascript ships with macOS; a bare system may lack it"
    need caffeinate "caffeinate ships with macOS"
fi

if [ ${#missing[@]} -eq 0 ]; then
    echo "    all optional tools present"
else
    echo "    optional, missing:"
    for item in "${missing[@]}"; do echo "      - $item"; done
    echo "    The agent reports these as needs-package and still runs."
fi

# ---------------------------------------------------------------------------
#  5. Config and token
# ---------------------------------------------------------------------------
if [ ! -f config.json ]; then
    echo "==> Writing config.json from defaults"
    "$VENV_PY" - <<'PY'
import json
from pathlib import Path

defaults = {
    "server": {"host": "127.0.0.1", "port": 8767},
    "admin": {"enabled": True, "port": 8768},
    "tunnel": {"mode": "tailscale", "expose": "public"},
}
Path("config.json").write_text(json.dumps(defaults, indent=2) + "\n", encoding="utf-8")
PY
else
    echo "==> config.json already exists, leaving it alone"
fi

if [ ! -f secret-token.txt ]; then
    echo "==> Generating secret-token.txt"
    "$VENV_PY" - <<'PY'
import secrets
from pathlib import Path

path = Path("secret-token.txt")
path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
try:
    path.chmod(0o600)
except OSError:
    pass
print("    written (chmod 600)")
PY
fi

if [ ! -f admin-token.txt ]; then
    echo "==> Generating admin-token.txt"
    "$VENV_PY" - <<'PY'
import secrets
from pathlib import Path

path = Path("admin-token.txt")
path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
try:
    path.chmod(0o600)
except OSError:
    pass
print("    written (chmod 600)")
PY
fi

# ---------------------------------------------------------------------------
#  6. Verify
# ---------------------------------------------------------------------------
echo "==> Verifying the install"
if "$VENV_PY" - <<'PY'
import importlib.metadata as metadata
import sys

try:
    import mcp  # noqa: F401
except ImportError as exc:
    print(f"    FAIL: mcp is not importable: {exc}")
    raise SystemExit(1)

version = metadata.version("mcp")
if int(version.split(".")[0]) >= 2:
    print(f"    FAIL: mcp {version} is 2.x, but this server needs 1.x (FastMCP)")
    raise SystemExit(1)
print(f"    mcp {version}")
raise SystemExit(0)
PY
then
    echo "==> Ready. Start with: ./start.sh"
else
    echo "Setup finished with problems; see the messages above." >&2
    exit 1
fi

if [ "$SKIPPED" = "1" ]; then
    echo ""
    echo "Some dependencies were skipped. The agent still runs; capabilities"
    echo "that need them report needs-package in the dashboard and in --status."
fi
