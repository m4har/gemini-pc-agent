#!/usr/bin/env bash
# =============================================================================
#  Gemini PC Agent - start / stop / status (macOS and Linux)
#
#  Usage:
#     ./start.sh                      # start with the mode from config.json
#     ./start.sh --stop               # stop everything this agent started
#     ./start.sh --status             # health, PIDs, ports, capability summary
#     ./start.sh --mode tailscale     # tailscale | cloudflare | none
#     ./start.sh --port 8790          # override the MCP port
#
#  This is the POSIX counterpart of start.ps1 and behaves the same way:
#  config.json is the single source of truth, explicit flags win over it, and
#  the dashboard refuses to run on the same port as the MCP server.
# =============================================================================

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
LOGS="$ROOT/logs"
mkdir -p "$LOGS"

STATE_FILE="$LOGS/state.json"
HEARTBEAT="$LOGS/heartbeat.json"
RUNTIME_FILE="$LOGS/runtime.json"
URL_FILE="$ROOT/public-url.txt"
TOKEN_FILE="$ROOT/secret-token.txt"
ADMIN_TOKEN_FILE="$ROOT/admin-token.txt"
CONFIG_FILE="$ROOT/config.json"

MODE_OVERRIDE=""
PORT_OVERRIDE=""
DO_STOP=0
DO_STATUS=0

usage() {
    sed -n '3,14p' "${BASH_SOURCE[0]}" | sed 's/^#  \{0,1\}//'
}

while [ $# -gt 0 ]; do
    case "$1" in
        --stop|-Stop) DO_STOP=1 ;;
        --status|-Status) DO_STATUS=1 ;;
        --mode|-Mode) MODE_OVERRIDE="${2:-}"; shift ;;
        --port|-Port) PORT_OVERRIDE="${2:-}"; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

# ---------------------------------------------------------------------------
#  Python: prefer the project venv, fall back to the system interpreter.
# ---------------------------------------------------------------------------
if [ -x "$ROOT/.venv/bin/python" ]; then
    PYTHON="$ROOT/.venv/bin/python"
else
    PYTHON="$(command -v python3 || command -v python || true)"
fi
if [ -z "${PYTHON:-}" ]; then
    echo "No python3 found. Install Python 3.10+ and run ./setup.sh first." >&2
    exit 1
fi

# config.json is JSON, so let Python read it rather than guessing with sed.
read_config() {
    "$PYTHON" - "$CONFIG_FILE" <<'PY'
import json
import sys
from pathlib import Path

defaults = {
    "port": 8767,
    "host": "127.0.0.1",
    "mode": "tailscale",
    "expose": "public",
    "admin_enabled": True,
    "admin_port": 8768,
    "https_port": 443,
    "admin_host": "127.0.0.1",
}
path = Path(sys.argv[1])
if path.exists():
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raw = {}
    server = raw.get("server") or {}
    tunnel = raw.get("tunnel") or {}
    admin = raw.get("admin") or {}
    if server.get("port"):
        defaults["port"] = int(server["port"])
    if server.get("host"):
        defaults["host"] = str(server["host"])
    if tunnel.get("mode"):
        defaults["mode"] = str(tunnel["mode"])
    if tunnel.get("expose") in ("public", "private"):
        defaults["expose"] = tunnel["expose"]
    if admin.get("enabled") is not None:
        defaults["admin_enabled"] = bool(admin["enabled"])
    if admin.get("port"):
        defaults["admin_port"] = int(admin["port"])
    if tunnel.get("https_port"):
        defaults["https_port"] = int(tunnel["https_port"])
    if admin.get("host"):
        defaults["admin_host"] = str(admin["host"])
print(
    f"{defaults['port']} {defaults['mode']} {defaults['expose']} "
    f"{1 if defaults['admin_enabled'] else 0} {defaults['admin_port']} "
    f"{defaults['host']} {defaults['https_port']} {defaults['admin_host']}"
)
PY
}

read -r CFG_PORT CFG_MODE CFG_EXPOSE CFG_ADMIN_ENABLED CFG_ADMIN_PORT CFG_HOST CFG_HTTPS_PORT CFG_ADMIN_HOST <<EOF
$(read_config)
EOF

PORT="${PORT_OVERRIDE:-$CFG_PORT}"
HOST="${CFG_HOST:-127.0.0.1}"
HTTPS_PORT="${CFG_HTTPS_PORT:-443}"
ADMIN_HOST="${CFG_ADMIN_HOST:-127.0.0.1}"
MODE="${MODE_OVERRIDE:-$CFG_MODE}"
EXPOSE="$CFG_EXPOSE"
ADMIN_ENABLED="$CFG_ADMIN_ENABLED"
ADMIN_PORT="$CFG_ADMIN_PORT"

if [ "$ADMIN_ENABLED" = "1" ] && [ "$ADMIN_PORT" = "$PORT" ]; then
    echo "SECURITY REFUSAL: admin.port ($ADMIN_PORT) must NOT equal MCP/tunnel port ($PORT)." >&2
    exit 1
fi

# ---------------------------------------------------------------------------
#  Process helpers
# ---------------------------------------------------------------------------

# PIDs of this checkout's python processes, matched on the absolute script path
# so a second copy of the repo does not interfere.
pids_for() {
    local script="$1"
    pgrep -f "$ROOT/$script" 2>/dev/null | tr '\n' ' '
}

all_pids() {
    for s in watchdog.py server.py admin.py; do
        pids_for "$s"
    done
}

kill_tree() {
    local pid="$1"
    [ -z "$pid" ] && return 0
    kill -TERM "$pid" 2>/dev/null || return 0
    local i=0
    while [ $i -lt 20 ] && kill -0 "$pid" 2>/dev/null; do
        sleep 0.2
        i=$((i + 1))
    done
    kill -KILL "$pid" 2>/dev/null || true
}

stop_agent() {
    echo "Stopping Gemini PC Agent..."
    if [ -f "$STATE_FILE" ]; then
        local state_pids
        state_pids="$("$PYTHON" - "$STATE_FILE" <<'PY'
import json
import sys

try:
    data = json.loads(open(sys.argv[1], encoding="utf-8-sig").read())
except (OSError, ValueError):
    raise SystemExit(0)
for key in ("watchdog_pid", "server_pid", "admin_pid", "tunnel_pid"):
    value = data.get(key)
    if isinstance(value, int) and value > 0:
        print(value)
PY
)"
        for pid in $state_pids; do
            kill_tree "$pid"
            echo "  killed PID $pid"
        done
        rm -f "$STATE_FILE"
    fi

    # Anything still alive from this checkout (survives a lost state file).
    for pid in $(all_pids); do
        kill_tree "$pid"
        echo "  killed leftover PID $pid"
    done

    if [ "$MODE" = "tailscale" ] && command -v tailscale >/dev/null 2>&1; then
        # Take down both the configured port and the default 443: an older run
        # may have left a handler on 443 that competes with whatever else the
        # machine serves there.
        for _p in 443 "$HTTPS_PORT"; do
            tailscale funnel --https="$_p" off >/dev/null 2>&1 || true
            tailscale serve --https="$_p" off >/dev/null 2>&1 || true
        done
        echo "  tailscale funnel/serve off"
    fi

    rm -f "$HEARTBEAT"
    echo "Stopped."
}

port_listening() {
    local port="$1"
    if command -v ss >/dev/null 2>&1; then
        ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${port}$"
    elif command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1
    else
        "$PYTHON" - "$port" <<'PY'
import socket
import sys

sock = socket.socket()
sock.settimeout(1.0)
try:
    sock.connect(("127.0.0.1", int(sys.argv[1])))
except OSError:
    raise SystemExit(1)
finally:
    sock.close()
raise SystemExit(0)
PY
    fi
}

public_url() {
    if [ "$MODE" = "tailscale" ] && command -v tailscale >/dev/null 2>&1; then
        local sub="funnel"
        [ "$EXPOSE" = "private" ] && sub="serve"
        "$PYTHON" - "$sub" <<'PY'
import json
import subprocess
import sys

sub = sys.argv[1]
try:
    raw = subprocess.run(
        ["tailscale", sub, "status", "--json"], capture_output=True, text=True, timeout=10
    ).stdout
    data = json.loads(raw or "{}")
except (OSError, ValueError, subprocess.SubprocessError):
    raise SystemExit(0)
for key in ("AllowFunnel", "Web"):
    for host in (data.get(key) or {}):
        hostname = str(host).removesuffix(":443")
        if hostname:
            print(f"https://{hostname}")
            raise SystemExit(0)
PY
    elif [ "$MODE" = "cloudflare" ] && [ -f "$URL_FILE" ]; then
        tr -d '\r\n' <"$URL_FILE" | sed 's:/mcp$::'
    fi
}

health_summary() {
    local url="http://127.0.0.1:$1/health"
    # When called with a full https:// URL instead of a port, probe it directly.
    "$PYTHON" - "$url" <<'PY'
import json
import sys
import urllib.request

try:
    with urllib.request.urlopen(sys.argv[1], timeout=5) as response:
        data = json.loads(response.read().decode("utf-8", "replace"))
    print(f"OK (tools={data.get('tools')}, auth={data.get('auth')})")
except Exception as exc:  # network, JSON, HTTP status
    print(f"FAILED ({exc})")
PY
}

public_health_summary() {
    "$PYTHON" - "$1" <<'PY'
import json
import sys
import urllib.request

try:
    with urllib.request.urlopen(sys.argv[1], timeout=8) as response:
        data = json.loads(response.read().decode("utf-8", "replace"))
    print(f"OK (tools={data.get('tools')}, auth={data.get('auth')})")
except Exception as exc:
    print(f"FAILED ({exc})")
PY
}

# ---------------------------------------------------------------------------
#  STATUS
# ---------------------------------------------------------------------------
show_status() {
    echo "===SUMMARY==="

    local beat_alive=0
    if [ -f "$HEARTBEAT" ]; then
        local beat_out
        beat_out="$("$PYTHON" - "$HEARTBEAT" <<'PY'
import json
import sys
from datetime import datetime

path = sys.argv[1]
try:
    data = json.loads(open(path, encoding="utf-8-sig").read())
except (OSError, ValueError):
    raise SystemExit(0)

stamp = data.get("timestamp")
alive = bool(data.get("alive"))
if not stamp:
    raise SystemExit(0)
try:
    age = int((datetime.now() - datetime.fromisoformat(str(stamp))).total_seconds())
except ValueError:
    raise SystemExit(0)

# A heartbeat file is not proof of life: it survives a crash. Only a fresh
# beat counts, which is exactly what start.ps1 does on Windows.
if alive and age <= 90:
    print(f"ALIVE {age} {data.get('mode')} {data.get('port')}")
else:
    print(f"DEAD {age} {data.get('mode')} {data.get('port')}")
PY
)"
        case "$beat_out" in
            ALIVE*)
                beat_alive=1
                set -- $beat_out
                echo "Watchdog: ALIVE (last beat ${2}s ago)"
                echo "Mode: $3  Port: $4"
                ;;
            DEAD*)
                set -- $beat_out
                echo "Watchdog: DEAD (heartbeat stale: ${2}s ago)"
                echo "  -> agent is running unsupervised; run start.sh to recover"
                ;;
            *) echo "Watchdog: STOPPED" ;;
        esac
    else
        echo "Watchdog: STOPPED"
    fi

    local wd_pids
    wd_pids="$(pids_for watchdog.py)"
    if [ -n "${wd_pids// /}" ]; then
        echo "WatchdogPID: $(echo "$wd_pids" | awk '{print $1}') (running)"
    else
        echo "WatchdogPID: not running"
    fi

    if [ "$beat_alive" = "0" ]; then
        local srv_pids
        srv_pids="$(pids_for server.py)"
        if [ -n "${srv_pids// /}" ]; then
            echo "MCPServer: running (UNSUPERVISED) PID=$(echo "$srv_pids" | awk '{print $1}')"
        fi
    fi

    echo "LocalHealth: $(health_summary "$PORT")"

    if [ "$ADMIN_ENABLED" = "1" ]; then
        local admin_where="localhost only"
        case "$ADMIN_HOST" in 127.0.0.1|localhost|::1) ;; *) admin_where="reachable on this host's interfaces" ;; esac
        echo "AdminHealth: $(health_summary "$ADMIN_PORT") (http://$ADMIN_HOST:$ADMIN_PORT, $admin_where)"
    fi

    local pub
    pub="$(public_url)"
    if [ -n "$pub" ]; then
        echo "PublicURL: $pub"
        echo "PublicHealth: $(public_health_summary "$pub/health")"
    else
        echo "PublicURL: (none)"
    fi

    if [ -f "$TOKEN_FILE" ]; then
        echo "Auth: token required (secret-token.txt present)"
    else
        echo "Auth: NONE (open endpoint)"
    fi

    # What this host can actually do. Same data /api/platform serves.
    echo "Capabilities:"
    ( cd "$ROOT" && AGENT_PLATFORM="$(uname -s | tr '[:upper:]' '[:lower:]')" \
        "$PYTHON" - <<'PY'
import agent_platform
from agent_platform import caps

try:
    backend = agent_platform.current()
    report = caps.report(backend)
except Exception as exc:  # a broken backend must not break --status
    print(f"  (capability probe failed: {exc})")
    raise SystemExit(0)

print("  " + caps.render(report).replace("\n", "\n  ").rstrip())
PY
    ) || echo "  (capability probe failed)"

    echo "============="
}

# ---------------------------------------------------------------------------
#  START
# ---------------------------------------------------------------------------
start_agent() {
    local running
    running="$(all_pids)"
    if [ -n "${running// /}" ]; then
        echo "An instance is already running (PID $running). Run ./start.sh --stop first."
        echo "Refusing to start a second one."
        exit 1
    fi

    if [ "$ADMIN_ENABLED" = "1" ] && [ ! -f "$ADMIN_TOKEN_FILE" ]; then
        # admin-token.txt gates the dashboard. Generate it here rather than
        # shelling out to the PowerShell token script, which does not exist
        # on this platform.
        "$PYTHON" - "$ADMIN_TOKEN_FILE" <<'PY'
import secrets
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.exists():
    path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
PY
        echo "Generated $ADMIN_TOKEN_FILE"
    fi

    local token=""
    if [ -f "$TOKEN_FILE" ]; then
        token="$(tr -d '\r\n' <"$TOKEN_FILE")"
    fi

    local public=""
    if [ "$MODE" = "tailscale" ]; then
        if ! command -v tailscale >/dev/null 2>&1; then
            echo "tailscale is not installed. Install it or use --mode cloudflare." >&2
            exit 1
        fi
        local sub="funnel"
        [ "$EXPOSE" = "private" ] && sub="serve"
        tailscale "$sub" --https="$HTTPS_PORT" --bg "$PORT" >/dev/null 2>&1 || true
        sleep 2
        public="$(public_url)"
        if [ -z "$public" ]; then
            echo "Could not determine the Tailscale ($EXPOSE) URL." >&2
            tailscale "$sub" status >&2 || true
            exit 1
        fi
    elif [ "$MODE" = "cloudflare" ]; then
        if ! command -v cloudflared >/dev/null 2>&1; then
            echo "cloudflared is not installed. Install it or use --mode tailscale." >&2
            exit 1
        fi
    fi

    # The venv pins a known-good mcp 1.x; a system-wide 2.x breaks FastMCP.
    if [ -x "$ROOT/.venv/bin/python" ]; then
        local mcp_major
        mcp_major="$("$ROOT/.venv/bin/python" - 2>/dev/null <<'PY'
import importlib.metadata as metadata

try:
    print(metadata.version("mcp").split(".")[0])
except Exception:
    print("")
PY
)" || true
        if [ -n "$mcp_major" ] && [ "$mcp_major" -ge 2 ] 2>/dev/null; then
            echo "The venv has mcp $mcp_major.x but this server needs 1.x (FastMCP). Fix with:" >&2
            echo "  .venv/bin/python -m pip install -r requirements.txt -r requirements-posix.txt --force-reinstall" >&2
            exit 1
        fi
    else
        echo "Warning: no .venv found, falling back to the system Python." >&2
        echo "  Run ./setup.sh to create one and avoid dependency drift." >&2
    fi

    # The watchdog reads this file, not the environment: a detached process on
    # any OS may not inherit it.
    GEMINI_AGENT_TOKEN="$token" MODE="$MODE" EXPOSE="$EXPOSE" PORT="$PORT" \
        HOST="$HOST" ADMIN_ENABLED="$ADMIN_ENABLED" ADMIN_PORT="$ADMIN_PORT" \
        "$PYTHON" - "$RUNTIME_FILE" <<'PY'
import json
import os
import sys

payload = {
    "mode": os.environ["MODE"],
    "expose": os.environ["EXPOSE"],
    "target": int(os.environ["PORT"]),
    "port": int(os.environ["PORT"]),
    "host": os.environ["HOST"],
    "token": os.environ["GEMINI_AGENT_TOKEN"],
    "admin_enabled": os.environ["ADMIN_ENABLED"] == "1",
    "admin_port": int(os.environ["ADMIN_PORT"]),
}
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    json.dump(payload, handle, indent=2)
PY

    GEMINI_AGENT_TOKEN="$token" nohup "$PYTHON" "$ROOT/watchdog.py" \
        >>"$LOGS/watchdog.out.log" 2>>"$LOGS/watchdog.err.log" &
    local watchdog_pid=$!

    local i=0
    while [ $i -lt 60 ]; do
        sleep 0.5
        if port_listening "$PORT"; then break; fi
        i=$((i + 1))
    done
    if ! port_listening "$PORT"; then
        echo "MCP server failed to start on port $PORT." >&2
        tail -n 20 "$LOGS/watchdog.err.log" >&2 2>/dev/null || true
        exit 1
    fi

    local server_pid admin_pid tunnel_pid mcp_url=""
    server_pid="$(pids_for server.py | awk '{print $1}')"
    admin_pid=""
    if [ "$ADMIN_ENABLED" = "1" ]; then
        i=0
        while [ $i -lt 20 ]; do
            port_listening "$ADMIN_PORT" && break
            sleep 0.3
            i=$((i + 1))
        done
        admin_pid="$(pids_for admin.py | awk '{print $1}')"
    fi
    tunnel_pid=""
    if [ "$MODE" = "cloudflare" ]; then
        tunnel_pid="$(pgrep -f 'cloudflared.*--url' 2>/dev/null | head -n1)"
        i=0
        while [ $i -lt 60 ] && [ -z "$public" ]; do
            sleep 1
            public="$(grep -hoE 'https://[a-z0-9-]+\.trycloudflare\.com' \
                "$LOGS/tunnel.log" "$LOGS/tunnel.err.log" 2>/dev/null | tail -n1)"
            i=$((i + 1))
        done
    fi

    if [ -n "$public" ]; then
        if [ -n "$token" ]; then
            mcp_url="$public/$token/mcp"
        else
            mcp_url="$public/mcp"
        fi
        printf '%s' "$mcp_url" >"$URL_FILE"
        copy_to_clipboard "$mcp_url"
    fi

    MODE="$MODE" PORT="$PORT" ADMIN_PORT="$ADMIN_PORT" PUBLIC="$public" \
        WATCHDOG_PID="$watchdog_pid" SERVER_PID="${server_pid:-}" \
        ADMIN_PID="${admin_pid:-}" TUNNEL_PID="${tunnel_pid:-}" \
        "$PYTHON" - "$STATE_FILE" <<'PY'
import json
import os
import sys
from datetime import datetime


def as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


payload = {
    "started_at": datetime.now().isoformat(timespec="seconds"),
    "watchdog_pid": as_int(os.environ.get("WATCHDOG_PID")),
    "server_pid": as_int(os.environ.get("SERVER_PID")),
    "admin_pid": as_int(os.environ.get("ADMIN_PID")),
    "tunnel_pid": as_int(os.environ.get("TUNNEL_PID")),
    "port": as_int(os.environ["PORT"]),
    "admin_port": as_int(os.environ["ADMIN_PORT"]),
    "mode": os.environ["MODE"],
    "url": os.environ.get("PUBLIC") or None,
}
with open(sys.argv[1], "w", encoding="utf-8") as handle:
    json.dump(payload, handle, indent=2)
PY

    echo "===SUMMARY==="
    echo "Mode: $MODE"
    echo "Watchdog: running  PID=$watchdog_pid"
    echo "MCP_Server: running  PID=${server_pid:-unknown}  ${HOST}:${PORT}"
    if [ "$ADMIN_ENABLED" = "1" ]; then
        local admin_where="localhost only"
        case "$ADMIN_HOST" in 127.0.0.1|localhost|::1) ;; *) admin_where="reachable on this host's interfaces" ;; esac
        echo "Admin_UI: running  PID=${admin_pid:-unknown}  http://$ADMIN_HOST:$ADMIN_PORT ($admin_where)"
    fi
    [ "$MODE" = "cloudflare" ] && echo "Tunnel: running  PID=${tunnel_pid:-unknown}"
    echo "PublicURL: ${public:-none}"
    [ -n "$mcp_url" ] && echo "MCP_Endpoint: $mcp_url"
    echo "Auth: $([ -n "$token" ] && echo 'token required' || echo 'NONE (open endpoint)')"
    echo "StateFile: $STATE_FILE"
    echo "============="
}

copy_to_clipboard() {
    local text="$1"
    if command -v pbcopy >/dev/null 2>&1; then
        printf '%s' "$text" | pbcopy
    elif command -v wl-copy >/dev/null 2>&1; then
        printf '%s' "$text" | wl-copy
    elif command -v xclip >/dev/null 2>&1; then
        printf '%s' "$text" | xclip -selection clipboard
    elif command -v xsel >/dev/null 2>&1; then
        printf '%s' "$text" | xsel --clipboard --input
    else
        return 1
    fi
}

# ---------------------------------------------------------------------------
#  Dispatch
# ---------------------------------------------------------------------------
if [ "$DO_STOP" = "1" ]; then
    stop_agent
    exit 0
fi

if [ "$DO_STATUS" = "1" ]; then
    show_status
    exit 0
fi

start_agent
