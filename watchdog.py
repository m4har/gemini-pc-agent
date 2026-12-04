r"""
Watchdog for the Gemini PC Agent.

Keeps the MCP server and the public tunnel alive:
  - restarts the MCP server if it crashes
  - restarts the tunnel if it drops
  - writes a heartbeat file so `status` can tell whether it is alive

Run detached (see start.ps1). Logs to logs\\watchdog.log.

Configuration comes from logs\\runtime.json, NOT from environment variables:
the process is spawned through WMI, which does not inherit the parent's
environment.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import agent_platform
import config as cfg

BASE = Path(__file__).resolve().parent
LOGS = BASE / "logs"
SHOTS = BASE / "shots"
TASKS_FILE = BASE / "tasks.json"
LOGS.mkdir(parents=True, exist_ok=True)

LOG_FILE = LOGS / "watchdog.log"
HEARTBEAT = LOGS / "heartbeat.json"
STATE = LOGS / "watchdog-state.json"
RUNTIME = LOGS / "runtime.json"

DEFAULT_PORT = 8767
RESTART_DELAY = 5
HEARTBEAT_INTERVAL = 30


# Set from runtime.json at startup.
PORT = DEFAULT_PORT
HOST = "127.0.0.1"


def ignore_console_signals() -> None:
    """Never die from a console control event or a closing terminal."""
    agent_platform.current().ignore_console_signals()


def log(msg: str) -> None:
    stamp = datetime.now().isoformat(timespec="seconds")
    try:
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] {msg}\n")
    except OSError:
        pass


def port_alive(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=3):
            return True
    except OSError:
        return False


def read_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(**kw) -> None:
    data = read_state()
    data.update(kw)
    try:
        STATE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def read_runtime() -> dict:
    """Read runtime.json written by start.ps1.

    WMI-spawned processes do not inherit environment variables, so the config
    is passed through a file instead.
    """
    cfg = {
        "mode": "tailscale",
        "target": None,
        "token": "",
        "port": DEFAULT_PORT,
        "admin_enabled": True,
        "admin_port": 8768,
    }
    try:
        data = json.loads(RUNTIME.read_text(encoding="utf-8-sig"))
        cfg.update({k: v for k, v in data.items() if v is not None})
    except (OSError, ValueError):
        pass
    return cfg


def spawn_server(port: int) -> subprocess.Popen:
    # Prefer the project venv: it pins `mcp` to a known-good version, so a
    # system-wide pip upgrade cannot break this agent.
    be = agent_platform.current()
    venv_python = Path(be.venv_python())
    python = str(venv_python) if venv_python.exists() else sys.executable
    out = open(LOGS / "server.out.log", "a", encoding="utf-8")
    err = open(LOGS / "server.err.log", "a", encoding="utf-8")
    log(f"starting MCP server on {HOST}:{port} (python: {python})")
    # The port is passed as argv because env vars are not inherited.
    # creation_flags(new_group=True) plus start_new_session detaches the
    # child from any console, so a console control event cannot reach it.
    return subprocess.Popen(
        [python, str(BASE / "server.py"), str(port), HOST],
        cwd=str(BASE),
        stdout=out,
        stderr=err,
        creationflags=be.creation_flags(new_group=True),
        start_new_session=os.name != "nt",
        close_fds=True,
    )


def spawn_admin(port: int) -> subprocess.Popen:
    be = agent_platform.current()
    venv_python = Path(be.venv_python())
    python = str(venv_python) if venv_python.exists() else sys.executable
    out = open(LOGS / "admin.out.log", "a", encoding="utf-8")
    err = open(LOGS / "admin.err.log", "a", encoding="utf-8")
    log(f"starting admin dashboard on 127.0.0.1:{port} (python: {python})")
    return subprocess.Popen(
        [python, str(BASE / "admin.py"), str(port)],
        cwd=str(BASE),
        stdout=out,
        stderr=err,
        creationflags=be.creation_flags(new_group=True),
        start_new_session=os.name != "nt",
        close_fds=True,
    )


def spawn_tunnel(mode: str, target: str, port: int, expose: str = "public") -> subprocess.Popen | None:
    """mode: 'tailscale' | 'cloudflare' | 'none'; expose: 'public' (funnel) | 'private' (serve)."""
    if mode == "none":
        return None

    be = agent_platform.current()
    tailscale_exe = be.find_binary("tailscale")
    cloudflared_exe = be.find_binary("cloudflared")

    if mode == "tailscale":
        if not tailscale_exe:
            log("tailscale executable not found")
            return None
        sub = "serve" if expose == "private" else "funnel"
        cmd = [tailscale_exe, sub, "--bg", str(target)]
        log(f"configuring tailscale {sub} -> {target}")
    else:
        if not cloudflared_exe:
            log("cloudflared not found")
            return None
        cmd = [
            cloudflared_exe,
            "tunnel",
            "--no-autoupdate",
            "--url",
            f"http://localhost:{port}",
        ]
        log(f"starting cloudflared quick tunnel -> {cmd[-1]}")

    out = open(LOGS / "tunnel.log", "a", encoding="utf-8")
    err = open(LOGS / "tunnel.err.log", "a", encoding="utf-8")
    return subprocess.Popen(
        cmd,
        cwd=str(BASE),
        stdout=out,
        stderr=err,
        creationflags=be.creation_flags(),
        start_new_session=os.name != "nt",
    )


def tailscale_funnel_configured(expose: str = "public") -> bool:
    """True when the tailscaled daemon still holds the funnel/serve config."""
    be = agent_platform.current()
    tailscale_exe = be.find_binary("tailscale")
    if not tailscale_exe:
        return False
    sub = "serve" if expose == "private" else "funnel"
    try:
        raw = subprocess.run(
            [tailscale_exe, sub, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=20,
            **agent_platform.current().hidden_console_kwargs(),
        )
        if raw.returncode != 0:
            return False
        data = json.loads(raw.stdout or "{}")
        web = data.get("Web") or {}
        return any(
            isinstance(v, dict) and "Handlers" in v for v in web.values()
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def run_maintenance() -> None:
    """F-302: Prune old screenshots and rotate oversized log files."""
    try:
        c = cfg.load()
        max_shots = int((c.get("features") or {}).get("shots_max_files", 50))
        max_log_bytes = int((c.get("logging") or {}).get("audit_max_bytes", 10_485_760))
    except Exception:
        max_shots = 50
        max_log_bytes = 10_485_760

    if SHOTS.exists() and max_shots > 0:
        try:
            pics = sorted(
                [p for p in SHOTS.iterdir() if p.is_file() and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for stale in pics[max_shots:]:
                stale.unlink(missing_ok=True)
        except OSError:
            pass

    if max_log_bytes > 0:
        for fname in ("actions.log", "watchdog.log", "server.out.log", "server.err.log", "admin.out.log", "admin.err.log"):
            lp = LOGS / fname
            try:
                if lp.exists() and lp.stat().st_size > max_log_bytes:
                    bak = LOGS / f"{fname}.1"
                    if bak.exists():
                        bak.unlink(missing_ok=True)
                    lp.replace(bak)
                    log(f"rotated log {fname} (> {max_log_bytes} bytes)")
            except OSError:
                pass


_RUNNING_TASK_IDS: set[str] = set()


def _exec_scheduled_task(task: dict) -> None:
    tid = str(task.get("id", ""))
    cmd = str(task.get("command", "")).strip()
    cwd = str(task.get("cwd") or BASE)
    if not cmd:
        _RUNNING_TASK_IDS.discard(tid)
        return
    try:
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + cmd,
            ],
            cwd=cwd if Path(cwd).is_dir() else str(BASE),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            **agent_platform.current().hidden_console_kwargs(),
        )
        rc = proc.returncode
        out_tail = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-1000:]
    except Exception as exc:
        rc = -1
        out_tail = f"ERROR: {exc}"

    try:
        items = json.loads(TASKS_FILE.read_text(encoding="utf-8-sig")) if TASKS_FILE.exists() else []
        if isinstance(items, list):
            for it in items:
                if it.get("id") == tid:
                    it["last_run_ts"] = time.time()
                    it["last_run_at"] = datetime.now().isoformat(timespec="seconds")
                    it["last_exit_code"] = rc
                    it["last_output"] = out_tail
                    break
            tmp = TASKS_FILE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, TASKS_FILE)
    except Exception:
        pass

    log(f"scheduled task '{task.get('name', tid)}' finished (exit={rc})")
    _RUNNING_TASK_IDS.discard(tid)


def run_due_scheduled_tasks() -> None:
    """F-303: Run due local scheduled tasks from tasks.json without Gemini."""
    try:
        if not cfg.get("features.scheduled_tasks", True):
            return
    except Exception:
        pass
    if not TASKS_FILE.exists():
        return
    try:
        items = json.loads(TASKS_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return
    if not isinstance(items, list):
        return

    now = time.time()
    now_dt = datetime.now()
    hhmm = now_dt.strftime("%H:%M")

    for task in items:
        if not task.get("enabled", True):
            continue
        tid = str(task.get("id", ""))
        if not tid or tid in _RUNNING_TASK_IDS:
            continue
        last_ts = float(task.get("last_run_ts") or 0)
        stype = str(task.get("schedule_type") or "interval").lower()

        due = False
        if stype == "daily":
            target_hhmm = str(task.get("daily_time") or "").strip()
            if target_hhmm == hhmm and (now - last_ts) > 90:
                due = True
        else:
            mins = max(1, int(task.get("interval_minutes") or 60))
            if (now - last_ts) >= mins * 60:
                due = True

        if due:
            _RUNNING_TASK_IDS.add(tid)
            log(f"triggering scheduled task '{task.get('name', tid)}'")
            threading.Thread(target=_exec_scheduled_task, args=(dict(task),), daemon=True).start()


def write_heartbeat(server, tunnel, mode: str, port: int, admin=None, admin_port: int | None = None) -> None:
    try:
        HEARTBEAT.write_text(
            json.dumps(
                {
                    "alive": True,
                    "timestamp": datetime.now().isoformat(timespec="seconds"),
                    "server_pid": server.pid if server else None,
                    "admin_pid": admin.pid if admin else None,
                    "tunnel_pid": tunnel.pid if tunnel else None,
                    "mode": mode,
                    "port": port,
                    "admin_port": admin_port,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass


def main() -> int:
    global PORT, HOST

    ignore_console_signals()

    runtime = read_runtime()
    mode = str(runtime.get("mode") or "tailscale").strip().lower()
    expose = str(runtime.get("expose") or "public").strip().lower()
    target = runtime.get("target")
    token = str(runtime.get("token") or "").strip()
    admin_enabled = bool(runtime.get("admin_enabled", True))
    try:
        admin_port = int(runtime.get("admin_port") or 8768)
    except (TypeError, ValueError):
        admin_port = 8768

    try:
        PORT = int(runtime.get("port") or DEFAULT_PORT)
    except (TypeError, ValueError):
        PORT = DEFAULT_PORT

    # Bind address comes from config.json via start.sh. Default stays loopback so
    # an old runtime.json without the key cannot silently widen the exposure.
    HOST = str(runtime.get("host") or "127.0.0.1")

    # `target` is the port the tunnel should forward to.
    if target is None:
        target = PORT
    else:
        try:
            target = int(target)
        except (TypeError, ValueError):
            target = PORT

    if admin_port == PORT or admin_port == target:
        log(f"refusing admin start: admin_port ({admin_port}) collides with MCP/tunnel port")
        admin_enabled = False

    if token:
        os.environ["GEMINI_AGENT_TOKEN"] = token

    log(
        f"watchdog starting (mode={mode}, target={target}, port={PORT}, "
        f"admin={'127.0.0.1:' + str(admin_port) if admin_enabled else 'off'}, "
        f"token={'yes' if token else 'no'})"
    )
    write_state(
        mode=mode,
        target=target,
        port=PORT,
        admin_port=admin_port if admin_enabled else None,
        started_at=datetime.now().isoformat(timespec="seconds"),
    )

    server: subprocess.Popen | None = None
    admin: subprocess.Popen | None = None
    tunnel: subprocess.Popen | None = None
    last_beat = 0.0
    last_maint = 0.0
    last_sched = 0.0

    while True:
        try:
            # --- MCP server ---
            if server is None or server.poll() is not None:
                if server is not None:
                    log(f"MCP server exited (code {server.returncode}) - restarting")
                server = spawn_server(PORT)
                write_state(server_pid=server.pid)
                time.sleep(2)

            # --- Admin dashboard (localhost only) ---
            if admin_enabled and (admin is None or admin.poll() is not None):
                if admin is not None:
                    log(f"admin dashboard exited (code {admin.returncode}) - restarting")
                admin = spawn_admin(admin_port)
                write_state(admin_pid=admin.pid)
                time.sleep(1)

            if not port_alive(PORT):
                log("port not accepting connections yet - waiting")
            else:
                # --- tunnel ---
                if mode == "tailscale":
                    if not tailscale_funnel_configured(expose):
                        log(f"tailscale {expose} config missing - re-applying")
                        spawn_tunnel(mode, target, PORT, expose=expose)
                        time.sleep(4)
                elif mode == "cloudflare":
                    if tunnel is None or tunnel.poll() is not None:
                        if tunnel is not None:
                            log(
                                f"cloudflared exited (code {tunnel.returncode}) "
                                "- restarting"
                            )
                        tunnel = spawn_tunnel(mode, target, PORT)
                        if tunnel is not None:
                            write_state(tunnel_pid=tunnel.pid)
                        time.sleep(3)

            # --- heartbeat, maintenance & local scheduler ---
            now = time.time()
            if now - last_beat >= HEARTBEAT_INTERVAL:
                last_beat = now
                write_heartbeat(server, tunnel, mode, PORT, admin=admin, admin_port=admin_port if admin_enabled else None)
            if now - last_maint >= 300:
                last_maint = now
                run_maintenance()
            if now - last_sched >= 30:
                last_sched = now
                run_due_scheduled_tasks()

            time.sleep(5)

        except KeyboardInterrupt:
            log("watchdog interrupted - exiting")
            break
        except Exception as exc:  # pragma: no cover
            log(f"watchdog error: {exc}")
            time.sleep(RESTART_DELAY)

    return 0


if __name__ == "__main__":
    sys.exit(main())
