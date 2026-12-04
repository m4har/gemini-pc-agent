"""Background job queue & long-running command manager (F-305)."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from mcp.types import ToolAnnotations

import agent_platform
import security

BASE_DIR = Path(__file__).resolve().parent.parent
LOGS_DIR = BASE_DIR / "logs"
JOBS_FILE = LOGS_DIR / "jobs.json"

_jobs_lock = threading.RLock()
_running_procs: dict[str, subprocess.Popen] = {}

RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
RW = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True)


def _load_jobs() -> list[dict[str, Any]]:
    data = security._read_json_retry(JOBS_FILE, [])
    return data if isinstance(data, list) else []


def _save_jobs(items: list[dict[str, Any]]) -> None:
    security._write_json_atomic(JOBS_FILE, items[-50:])


def _update_job(job_id: str, **fields: Any) -> None:
    with _jobs_lock:
        items = _load_jobs()
        for it in items:
            if it.get("id") == job_id:
                it.update(fields)
                break
        _save_jobs(items)


def _watch_job(job_id: str, proc: subprocess.Popen, log_fh) -> None:
    rc = proc.wait()
    try:
        log_fh.close()
    except OSError:
        pass
    with _jobs_lock:
        _running_procs.pop(job_id, None)
        items = _load_jobs()
        for it in items:
            if it.get("id") == job_id:
                if it.get("status") != "stopped":
                    it["status"] = "done" if rc == 0 else "failed"
                it["exit_code"] = rc
                it["finished_at"] = datetime.now().isoformat(timespec="seconds")
                break
        _save_jobs(items)


def start_background_job(
    command: str,
    *,
    shell: str = "",
    cwd: str | None = None,
    label: str = "",
) -> dict[str, Any]:
    """Launch a detached background command and stream stdout+stderr to logs/job_<id>.log."""
    ok_cmd, reason = security.check_command(command)
    if not ok_cmd:
        raise ValueError(reason)

    be = agent_platform.current()
    resolved = be.resolve_shell(shell)
    if isinstance(resolved, agent_platform.Unavailable):
        raise ValueError(resolved.message())

    workdir = cwd or str(Path.home())
    if not Path(workdir).is_dir():
        raise ValueError(f"Working directory does not exist: {workdir}")

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    job_id = f"job_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}"
    log_path = LOGS_DIR / f"{job_id}.log"

    argv = be.shell_command(command, resolved)

    log_fh = log_path.open("w", encoding="utf-8", errors="replace")
    spawn = be.spawn_shell(command, resolved)
    spawn.pop("cwd", None)
    if os.name == "nt":
        spawn.pop("start_new_session", None)
        spawn["creationflags"] = be.creation_flags(new_group=True)
    else:
        spawn.setdefault("start_new_session", True)

    proc = subprocess.Popen(
        argv,
        cwd=workdir,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        **spawn,
    )

    meta = {
        "id": job_id,
        "label": label or command[:60],
        "command": command,
        "shell": resolved,
        "cwd": workdir,
        "pid": proc.pid,
        "status": "running",
        "exit_code": None,
        "log_file": str(log_path),
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "finished_at": None,
    }
    with _jobs_lock:
        _running_procs[job_id] = proc
        items = _load_jobs()
        items.append(meta)
        _save_jobs(items)

    threading.Thread(target=_watch_job, args=(job_id, proc, log_fh), daemon=True).start()
    security.audit_log("start_job", f"id={job_id} pid={proc.pid} cmd={command[:140]!r}")
    return meta


def list_all_jobs() -> list[dict[str, Any]]:
    with _jobs_lock:
        items = _load_jobs()
        return list(reversed(items))


def get_job_detail(job_id: str, tail_lines: int = 80) -> dict[str, Any] | None:
    with _jobs_lock:
        items = _load_jobs()
        item = next((i for i in items if i.get("id") == job_id), None)
    if not item:
        return None
    out = ""
    log_path = Path(item.get("log_file", ""))
    if log_path.exists():
        try:
            lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            out = security.sanitize_output("\n".join(lines[-max(1, min(tail_lines, 500)) :]))
        except OSError:
            out = ""
    return {**item, "output_tail": out}


def stop_background_job(job_id: str) -> tuple[bool, str]:
    with _jobs_lock:
        items = _load_jobs()
        item = next((i for i in items if i.get("id") == job_id), None)
    if not item:
        return False, f"Job '{job_id}' not found."

    pid = item.get("pid")
    if pid:
        agent_platform.current().kill_pid_tree(int(pid))
    _update_job(job_id, status="stopped", finished_at=datetime.now().isoformat(timespec="seconds"))
    security.audit_log("stop_job", f"id={job_id} pid={pid}")
    return True, f"Stopped job {job_id} (pid={pid})"


def reconcile_stale_jobs() -> int:
    """Mark jobs left `running` by a previous process as gone.

    On Windows the record survived because a detached child outlived the
    server. On POSIX the child can outlive it too (it is in its own session),
    so the record is just as stale after a restart: the in-memory watcher that
    would have written the exit code is gone. Whichever platform, a `running`
    record whose pid is no longer alive is settled here instead of being
    reported as running forever.

    Returns how many records were settled.
    """
    settled = 0
    with _jobs_lock:
        items = _load_jobs()
        changed = False
        for it in items:
            if it.get("status") != "running":
                continue
            pid = it.get("pid")
            if pid and _pid_alive(int(pid)):
                continue
            it["status"] = "unknown"
            it["finished_at"] = it.get("finished_at") or datetime.now().isoformat(
                timespec="seconds"
            )
            it["note"] = "process ended while the agent was not watching"
            settled += 1
            changed = True
        if changed:
            _save_jobs(items)
    return settled


def _pid_alive(pid: int) -> bool:
    """Whether a process with this pid still exists."""
    if pid <= 0:
        return False
    return agent_platform.current().pid_alive(pid)


def register(mcp) -> None:
    reconcile_stale_jobs()

    @mcp.tool(annotations=RW, structured_output=False)
    def start_job(
        command: str,
        shell: str = "",
        cwd: str | None = None,
        label: str = "",
    ) -> str:
        """Start a long-running shell command in the background (non-blocking).

        Use get_job_output(job_id) to monitor progress and stop_job(job_id) to cancel.
        """
        try:
            meta = start_background_job(command, shell=shell, cwd=cwd, label=label)
        except Exception as exc:
            return f"ERROR: {exc}"
        return f"OK: started {meta['id']} (pid={meta['pid']})\nlog: {meta['log_file']}"

    @mcp.tool(annotations=RO, structured_output=False)
    def get_job_output(job_id: str, tail_lines: int = 80) -> str:
        """Check status and recent output of a background job."""
        detail = get_job_detail(job_id, tail_lines=tail_lines)
        if not detail:
            return f"ERROR: job not found: {job_id}"
        return (
            f"job: {detail['id']}  status: {detail['status']}  exit_code: {detail['exit_code']}\n"
            f"started: {detail['started_at']}  finished: {detail['finished_at']}\n"
            f"--- output (last {tail_lines} lines) ---\n{detail['output_tail']}"
        )

    @mcp.tool(annotations=RO, structured_output=False)
    def list_jobs() -> str:
        """List recent and currently running background jobs."""
        items = list_all_jobs()
        if not items:
            return "No background jobs recorded."
        rows = [
            f"{j['id']}  [{j['status']:7s}]  pid={j.get('pid')}  {j.get('label', '')}"
            for j in items[:30]
        ]
        return "\n".join(rows)

    @mcp.tool(annotations=RW, structured_output=False)
    def stop_job(job_id: str) -> str:
        """Terminate a running background job by job_id."""
        ok, msg = stop_background_job(job_id)
        return f"OK: {msg}" if ok else f"ERROR: {msg}"
