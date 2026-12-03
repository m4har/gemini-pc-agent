"""
Gemini Web -> PC Agent : MCP server for full Windows control.

Exposes the local PC to Gemini Web (Custom App / Developer Mode) over HTTPS
via a Cloudflare Quick Tunnel.

Transports served on the SAME port:
  - Streamable HTTP : POST/GET/DELETE /mcp      (preferred by Gemini)
  - SSE              : GET /sse + /messages/     (legacy fallback)

Run:
    python server.py
"""

from __future__ import annotations

import ctypes
import hmac
import os
import shlex
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import anyio
import pyperclip
import uvicorn
from mcp.server.fastmcp import FastMCP, Image
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

import config as cfg
import gui_libs
import security
from tools import browser as _tools_browser
from tools import files_ext as _tools_files_ext
from tools import git_tools as _tools_git
from tools import jobs as _tools_jobs
from tools import mcp_bridge as _mcp_bridge
from tools import power_sys as _tools_power_sys
from tools import productivity as _tools_productivity
from tools import uia as _tools_uia
from tools import window_ext as _tools_window_ext

# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------

HOST = os.environ.get("GEMINI_AGENT_HOST", "127.0.0.1")
PORT = int(os.environ.get("GEMINI_AGENT_PORT", "8767"))

# Command-line override: python server.py [PORT] [HOST]
# (WMI-spawned processes do not inherit environment variables reliably)
if len(sys.argv) > 1 and sys.argv[1].isdigit():
    PORT = int(sys.argv[1])
if len(sys.argv) > 2 and sys.argv[2]:
    HOST = sys.argv[2]

BASE_DIR = Path(__file__).resolve().parent
SHOTS_DIR = BASE_DIR / "shots"
LOGS_DIR = BASE_DIR / "logs"
SHOTS_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)
ACTION_LOG = LOGS_DIR / "actions.log"

# Optional shared secret. Leave empty for an open endpoint (Gemini: no auth).
MCP_TOKEN = os.environ.get("GEMINI_AGENT_TOKEN", "").strip()

# Version of the `mcp` package actually in use. This server is written against
# the FastMCP API of mcp 1.x; mcp 2.x renamed FastMCP -> MCPServer and broke
# it. Reported by /health so a broken environment is visible immediately.
try:
    from importlib.metadata import version as _pkg_version

    MCP_VERSION = _pkg_version("mcp")
except Exception:  # pragma: no cover
    MCP_VERSION = "unknown"

MAX_OUTPUT_CHARS = 50_000
COMMAND_TIMEOUT_DEFAULT = 120
COMMAND_TIMEOUT_MAX = 900

# --------------------------------------------------------------------------
# MCP server
# --------------------------------------------------------------------------

class PolicyFastMCP(FastMCP):
    """FastMCP with hot-reloaded Fase 2 security guardrails and Fase 6B external MCP bridge."""

    async def list_tools(self):
        tools = list(await super().list_tools())
        try:
            ext_tools = await _mcp_bridge.list_external_tools()
            tools.extend(ext_tools)
        except Exception:
            pass
        return [t for t in tools if security.effective_policy(t.name) != "deny"]

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        args = arguments or {}

        # 1. Sliding-window rate limit (F-205)
        ok_rl, reason_rl = security.check_rate_limit(name)
        if not ok_rl:
            raise ToolError(reason_rl)

        # 2. Per-tool policy (F-201)
        policy = security.effective_policy(name)
        if policy == "deny":
            security.audit_log("policy_denied", f"tool={name}")
            raise ToolError(f"ERROR: Tool '{name}' is blocked by security policy (deny).")

        # 2b. Access Scope enforcement: full / project / app / combined (F-602)
        ok_sc, reason_sc, args = security.check_access_scope(name, args)
        if not ok_sc:
            raise ToolError(reason_sc)
        arguments = args

        # 3. Path allowlist / denylist + hard-protected secrets (F-202, F-209)
        if name in ("read_file", "write_file", "edit_file", "read_image", "list_directory", "delete_path"):
            ok_p, reason_p = security.check_path_access(str(args.get("path", "")), tool_name=name)
            if not ok_p:
                raise ToolError(reason_p)
        elif name == "search_files":
            ok_p, reason_p = security.check_path_access(str(args.get("root", ".")), tool_name=name)
            if not ok_p:
                raise ToolError(reason_p)
        elif name == "move_path":
            for field in ("source", "destination"):
                ok_p, reason_p = security.check_path_access(str(args.get(field, "")), tool_name=name)
                if not ok_p:
                    raise ToolError(reason_p)
        elif name in ("git_status", "git_diff", "git_branch", "git_commit"):
            ok_p, reason_p = security.check_path_access(str(args.get("repo_path", ".")), tool_name=name)
            if not ok_p:
                raise ToolError(reason_p)

        # 4. Command regex denylist (F-203)
        if name in ("run_command", "start_job"):
            ok_cmd, reason_cmd = security.check_command(str(args.get("command", "")))
            if not ok_cmd:
                raise ToolError(reason_cmd)

        # 5. Approval workflow when policy == 'ask' (F-204)
        if policy == "ask":
            approved, reason_apr = await anyio.to_thread.run_sync(
                security.request_approval, name, args
            )
            if not approved:
                raise ToolError(reason_apr)

        # 6. Pre-mutation undo snapshot (F-206)
        if name in ("write_file", "edit_file", "delete_path"):
            snap_action = "write_file" if name == "edit_file" else name
            await anyio.to_thread.run_sync(
                security.snapshot_for_undo, snap_action, str(args.get("path", ""))
            )
        elif name == "move_path":
            await anyio.to_thread.run_sync(
                security.snapshot_for_undo,
                "move_path",
                str(args.get("source", "")),
                str(args.get("destination", "")),
            )

        # 7. Forward external MCP tools (F-603)
        if _mcp_bridge.parse_external_tool_name(name) is not None:
            try:
                return await _mcp_bridge.call_external_tool(name, args)
            except Exception as exc:
                raise ToolError(f"ERROR (external MCP '{name}'): {exc}") from exc

        return await super().call_tool(name, arguments)


mcp = PolicyFastMCP(
    name="WindowsPCAgent",
    instructions=(
        "Control the user's Windows PC. You can run shell commands, read/write "
        "files, take screenshots to SEE the screen, and control mouse + keyboard. "
        "Always take a screenshot before and after GUI actions so you can verify "
        "what happened. Destructive tools require user confirmation."
    ),
    host=HOST,
    port=PORT,
    streamable_http_path="/mcp",
    sse_path="/sse",
    message_path="/messages/",
    # Cloudflare proxies rewrite Host to <random>.trycloudflare.com.
    # DNS-rebinding protection would reject those with HTTP 421.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
RW = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True)


def _log(action: str, detail: str) -> None:
    """Append an audit entry for every mutating action."""
    stamp = datetime.now().isoformat(timespec="seconds")
    try:
        with ACTION_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"[{stamp}] {action} :: {detail}\n")
    except OSError:
        pass


def _clip(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if text is None:
        return ""
    if len(text) <= limit:
        return text
    dropped = len(text) - limit
    return text[:limit] + f"\n... [truncated {dropped} chars]"


def _require_session() -> None:
    """Refuse GUI control unless this process owns an interactive desktop.

    SESSIONNAME is not always exported into the environment, so on Windows we
    ask Windows directly: the current process must sit in the same session as
    the console (the session that owns the visible desktop / explorer.exe).
    Other platforms have no Win32 session to compare, so the gate only checks
    that the GUI library can load and reach a display.
    """
    if os.name != "nt":
        try:
            gui_libs.pyautogui()
        except RuntimeError as exc:
            raise RuntimeError(
                f"No interactive desktop available for GUI control: {exc}"
            ) from exc
        return

    import ctypes
    from ctypes import wintypes

    k32 = ctypes.windll.kernel32
    session_id = wintypes.DWORD()
    if not k32.ProcessIdToSessionId(wintypes.DWORD(os.getpid()), ctypes.byref(session_id)):
        raise RuntimeError("Could not determine the Windows session id for this process.")

    try:
        import win32ts  # type: ignore

        console_session = win32ts.WTSGetActiveConsoleSessionId()
    except Exception:
        console_session = None

    if console_session and console_session != session_id.value:
        raise RuntimeError(
            f"This MCP server runs in Windows session {session_id.value} but the active "
            f"console session is {console_session}. GUI control needs the server to run "
            f"inside the logged-in desktop session."
        )

    # Final proof: can we actually capture the screen?
    try:
        gui_libs.pyautogui().screenshot()
    except Exception as exc:
        raise RuntimeError(
            f"No interactive desktop available for GUI control: {exc}. "
            f"Start the server from a logged-in Windows session."
        ) from exc


# --------------------------------------------------------------------------
# Shell / system
# --------------------------------------------------------------------------


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    structured_output=False,
)
def run_command(
    command: str,
    shell: Literal["powershell", "cmd"] = "powershell",
    timeout: int = COMMAND_TIMEOUT_DEFAULT,
    cwd: str | None = None,
) -> str:
    """Execute a shell command on this PC and return stdout, stderr and exit code.

    Args:
        command: The command line to run.
        shell: "powershell" (default) or "cmd".
        timeout: Seconds to wait before killing the process (max 900).
        cwd: Optional working directory.
    """
    timeout = max(5, min(int(timeout), COMMAND_TIMEOUT_MAX))
    workdir = cwd or str(Path.home())
    if not Path(workdir).is_dir():
        return f"ERROR: working directory does not exist: {workdir}"

    _log("run_command", f"shell={shell} cwd={workdir} cmd={command!r}")

    if shell == "cmd":
        argv = ["cmd", "/d", "/c", command]
        prefix = ""
    else:
        argv = [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + command,
        ]
        prefix = ""

    started = time.time()
    try:
        proc = subprocess.run(
            argv,
            cwd=workdir,
            capture_output=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        out = security.sanitize_output((exc.stdout or b"").decode("utf-8", "replace"))
        err = security.sanitize_output((exc.stderr or b"").decode("utf-8", "replace"))
        return (
            f"TIMEOUT after {timeout}s (process killed)\n"
            f"--- stdout ---\n{_clip(prefix + out)}\n--- stderr ---\n{_clip(err)}"
        )
    except Exception as exc:  # pragma: no cover
        return f"ERROR: failed to launch command: {exc}"

    elapsed = time.time() - started
    out = security.sanitize_output(proc.stdout.decode("utf-8", "replace"))
    err = security.sanitize_output(proc.stderr.decode("utf-8", "replace"))
    return (
        f"exit_code: {proc.returncode}\n"
        f"elapsed: {elapsed:.2f}s\n"
        f"--- stdout ---\n{_clip(prefix + out)}\n"
        f"--- stderr ---\n{_clip(err)}"
    )


@mcp.tool(annotations=RO, structured_output=False)
def get_system_info() -> str:
    """Get OS, CPU, RAM, disk and session information about this PC."""
    import platform

    class _MemStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    mem = _MemStatus()
    mem.dwLength = ctypes.sizeof(_MemStatus)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem))

    total_gb = mem.ullTotalPhys / 1024**3
    free_gb = mem.ullAvailPhys / 1024**3

    disk = shutil.disk_usage("C:\\")
    try:
        import psutil  # type: ignore

        cpu_pct = psutil.cpu_percent(interval=0.2)
        procs = len(psutil.pids())
    except Exception:
        cpu_pct = "n/a"
        procs = "n/a"

    return (
        f"hostname: {platform.node()}\n"
        f"os: {platform.platform()}\n"
        f"python: {sys.version.split()[0]}\n"
        f"cpu_cores: {os.cpu_count()}  cpu_usage: {cpu_pct}\n"
        f"ram: {total_gb:.1f} GB total / {free_gb:.1f} GB free ({mem.dwMemoryLoad}% used)\n"
        f"disk_c: {disk.total / 1024**3:.1f} GB total / {disk.free / 1024**3:.1f} GB free\n"
        f"user: {os.environ.get('USERNAME', '?')}  session: {os.environ.get('SESSIONNAME', 'none')}\n"
        f"processes: {procs}\n"
        f"now: {datetime.now().isoformat(timespec='seconds')}"
    )


@mcp.tool(annotations=RO, structured_output=False)
def list_processes(name_filter: str = "") -> str:
    """List running processes, optionally filtered by a case-insensitive name fragment."""
    _require_session()
    out = subprocess.run(
        ["tasklist", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout
    rows = []
    needle = name_filter.lower().strip()
    for line in out.splitlines():
        if not line.strip():
            continue
        if needle and needle not in line.lower():
            continue
        rows.append(line)
    if not rows:
        return "No matching processes."
    return "\n".join(rows[:200]) + f"\n[total shown: {len(rows)}]"


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def kill_process(pid: int, force: bool = True) -> str:
    """Terminate a running process by PID."""
    _log("kill_process", f"pid={pid} force={force}")
    args = ["taskkill", "/PID", str(pid), "/T"]
    if force:
        args.append("/F")
    proc = subprocess.run(
        args,
        capture_output=True,
        text=True,
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return f"exit={proc.returncode}\n{proc.stdout.strip()}\n{proc.stderr.strip()}".strip()


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True),
    structured_output=False,
)
def open_application(target: str, arguments: str = "") -> str:
    """Launch an application, file, folder or URL.

    Args:
        target: Executable name/path, URL, document or folder to open.
        arguments: Optional command line arguments.
    """
    _log("open_application", f"target={target!r} args={arguments!r}")
    try:
        if arguments:
            argv = [target, *shlex.split(arguments, posix=False)]
            proc = subprocess.Popen(
                argv,
                shell=False,
                creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
            )
            time.sleep(1.0)
            return f"launched pid={proc.pid}: {target} {arguments}".strip()
        os.startfile(target)
        time.sleep(1.0)
        return f"launched: {target}"
    except Exception as exc:
        return f"ERROR: {exc}"


# --------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------


_READ_CACHE: dict[tuple, tuple[int, int, str]] = {}


@mcp.tool(annotations=RO, structured_output=False)
def read_file(
    path: str,
    max_bytes: int = 200_000,
    encoding: str = "utf-8",
    start_line: int | None = None,
    end_line: int | None = None,
) -> str:
    """Read a text file from disk, optionally sliced by 1-indexed line range.

    Args:
        path: Absolute or relative file path.
        max_bytes: Maximum number of bytes to read (default 200000).
        encoding: Text encoding (default utf-8).
        start_line: Optional 1-indexed first line to return.
        end_line: Optional 1-indexed last line to return (inclusive).
    """
    p = Path(path).expanduser()
    if not p.exists():
        return f"ERROR: file not found: {p}"
    if p.is_dir():
        return f"ERROR: path is a directory, use list_directory: {p}"

    use_cache = bool(cfg.get("features.tool_cache", True))
    st = p.stat()
    cache_key = (str(p.resolve()), max_bytes, encoding, start_line, end_line)
    if use_cache:
        cached = _READ_CACHE.get(cache_key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]

    if start_line is not None or end_line is not None:
        all_lines = p.read_text(encoding=encoding, errors="replace").splitlines()
        total = len(all_lines)
        s = max(1, int(start_line or 1))
        e = min(total, int(end_line or total))
        if s > e:
            return f"(empty range {s}-{e} of {total} lines)"
        numbered = [f"{idx}: {all_lines[idx - 1]}" for idx in range(s, e + 1)]
        result = _clip("\n".join(numbered)) + f"\n[lines {s}-{e} of {total}]"
    else:
        max_bytes = max(1, min(int(max_bytes), 5_000_000))
        data = p.read_bytes()[:max_bytes]
        text = data.decode(encoding, errors="replace")
        suffix = " [truncated]" if len(data) == max_bytes and st.st_size > max_bytes else ""
        result = f"{text}{suffix}"

    if use_cache:
        if len(_READ_CACHE) > 100:
            _READ_CACHE.clear()
        _READ_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, result)
    return result


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def write_file(path: str, content: str, append: bool = False, make_parents: bool = True) -> str:
    """Write text to a file, creating parent folders if needed.

    Args:
        path: Absolute or relative file path.
        content: Text content to write.
        append: Append instead of overwriting.
        make_parents: Create missing parent directories.
    """
    p = Path(path).expanduser()
    _log("write_file", f"path={p} append={append} bytes={len(content)}")
    try:
        if make_parents:
            p.parent.mkdir(parents=True, exist_ok=True)
        mode = "a" if append else "w"
        with p.open(mode, encoding="utf-8", newline="") as fh:
            fh.write(content)
    except Exception as exc:
        return f"ERROR: {exc}"
    return f"OK: {'appended to' if append else 'wrote'} {p} ({len(content)} chars)"


@mcp.tool(annotations=RO, structured_output=False)
def list_directory(path: str, recursive: bool = False, pattern: str = "*", limit: int = 500) -> str:
    """List files and folders in a directory.

    Args:
        path: Directory to list.
        recursive: Walk sub-directories too.
        pattern: Glob filter such as "*.txt" or "*".
        limit: Maximum entries to return.
    """
    root = Path(path).expanduser()
    if not root.is_dir():
        return f"ERROR: not a directory: {root}"
    limit = max(1, min(int(limit), 5000))
    entries: list[str] = []
    try:
        if recursive:
            for item in sorted(root.rglob(pattern)):
                try:
                    rel = item.relative_to(root)
                except ValueError:
                    rel = item
                kind = "D" if item.is_dir() else "F"
                size = "" if item.is_dir() else f"  {item.stat().st_size}B"
                entries.append(f"[{kind}] {rel}{size}")
                if len(entries) >= limit:
                    entries.append("... [truncated]")
                    break
        else:
            for item in sorted(root.glob(pattern)):
                kind = "D" if item.is_dir() else "F"
                size = "" if item.is_dir() else f"  {item.stat().st_size}B"
                entries.append(f"[{kind}] {item.name}{size}")
                if len(entries) >= limit:
                    entries.append("... [truncated]")
                    break
    except Exception as exc:
        return f"ERROR: {exc}"
    if not entries:
        return f"(empty) {root}"
    return "\n".join(entries)


@mcp.tool(annotations=RO, structured_output=False)
def search_files(query: str, root: str = ".", max_results: int = 100, search_content: bool = False) -> str:
    """Search for files by name (and optionally by content) under a root folder.

    Args:
        query: File name fragment, or content substring when search_content is True.
        root: Folder to search in.
        max_results: Maximum matches to return.
        search_content: Also grep inside text files.
    """
    base = Path(root).expanduser().resolve()
    if not base.is_dir():
        return f"ERROR: not a directory: {base}"
    max_results = max(1, min(int(max_results), 2000))
    hits: list[str] = []

    if not search_content:
        needle = query.lower()
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in {".git", "node_modules", "__pycache__", "$RECYCLE.BIN"}]
            for fn in filenames:
                if needle in fn.lower():
                    hits.append(str(Path(dirpath) / fn))
                    if len(hits) >= max_results:
                        break
            if len(hits) >= max_results:
                break
    else:
        needle = query.lower()
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in {".git", "node_modules", "__pycache__", "$RECYCLE.BIN"}]
            for fn in filenames:
                if security.is_hidden_secret_name(fn):
                    continue
                fp = Path(dirpath) / fn
                try:
                    if fp.stat().st_size > 5_000_000:
                        continue
                    text = fp.read_text(encoding="utf-8", errors="ignore").lower()
                except OSError:
                    continue
                if needle in text:
                    hits.append(str(fp))
                if len(hits) >= max_results:
                    break
            if len(hits) >= max_results:
                break

    if not hits:
        return f"No matches for {query!r} under {base}"
    return "\n".join(hits) + f"\n[total: {len(hits)}]"


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def delete_path(path: str, recursive: bool = False) -> str:
    """Delete a file or folder.

    Args:
        path: File or folder to delete.
        recursive: Allow deleting a non-empty folder.
    """
    p = Path(path).expanduser()
    _log("delete_path", f"path={p} recursive={recursive}")
    if not p.exists():
        return f"ERROR: not found: {p}"
    try:
        if p.is_dir():
            if not recursive:
                return f"ERROR: {p} is a folder. Set recursive=true to delete it."
            shutil.rmtree(p)
        else:
            p.unlink()
    except Exception as exc:
        return f"ERROR: {exc}"
    return f"OK: deleted {p}"


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def move_path(source: str, destination: str, overwrite: bool = False) -> str:
    """Move or rename a file/folder."""
    src = Path(source).expanduser()
    dst = Path(destination).expanduser()
    _log("move_path", f"src={src} dst={dst} overwrite={overwrite}")
    if not src.exists():
        return f"ERROR: source not found: {src}"
    if dst.exists() and not overwrite:
        return f"ERROR: destination already exists (use overwrite=true): {dst}"
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
    except Exception as exc:
        return f"ERROR: {exc}"
    return f"OK: moved {src} -> {dst}"


# --------------------------------------------------------------------------
# Screen
# --------------------------------------------------------------------------


def _list_monitors() -> list[tuple[int, int, int, int]]:
    """Return list of (left, top, right, bottom) for all connected monitors."""
    from ctypes import wintypes

    monitors: list[tuple[int, int, int, int]] = []

    class _RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    cb_type = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(_RECT), wintypes.LPARAM)

    def _cb(_hmon, _hdc, lprect, _lparam):
        r = lprect.contents
        monitors.append((r.left, r.top, r.right, r.bottom))
        return 1

    ctypes.windll.user32.EnumDisplayMonitors(0, 0, cb_type(_cb), 0)
    return monitors


def _draw_coord_grid(img, origin_x: int = 0, origin_y: int = 0, step: int = 200):
    from PIL import ImageDraw

    draw = ImageDraw.Draw(img)
    w, h = img.size
    for x in range(step, w, step):
        draw.line([(x, 0), (x, h)], fill=(56, 189, 248), width=1)
        draw.text((x + 3, 4), str(origin_x + x), fill=(250, 204, 21))
    for y in range(step, h, step):
        draw.line([(0, y), (w, y)], fill=(56, 189, 248), width=1)
        draw.text((4, y + 3), str(origin_y + y), fill=(250, 204, 21))
    return img


@mcp.tool(annotations=RO, structured_output=False)
def take_screenshot(
    monitor: int | None = None,
    window_title: str = "",
    region: str = "",
    grid: bool = False,
    img_format: Literal["png", "jpeg"] = "png",
    quality: int = 80,
    max_width: int = 0,
) -> Image:
    """Capture the screen (full, specific monitor, window, or region) with optional coordinate grid and JPEG compression.

    Args:
        monitor: None = primary screen, 0 = all monitors combined, 1..N = specific monitor index.
        window_title: Optional partial window title to capture only that window's bounds.
        region: Optional "x,y,w,h" rectangle to crop.
        grid: Draw a coordinate grid overlay (every 200px) to help aim mouse clicks precisely.
        img_format: "png" (default) or "jpeg" (smaller & faster).
        quality: JPEG quality 30-95 (default 80).
        max_width: Optional max width in pixels to downscale (0 = original resolution).
    """
    from PIL import Image as PILImage
    from PIL import ImageGrab

    _require_session()
    origin_x, origin_y = 0, 0

    if window_title.strip():
        needle = window_title.strip().lower()
        target_win = next(
            (w for w in gui_libs.pygetwindow().getAllWindows() if w.title and needle in w.title.lower()),
            None,
        )
        if not target_win:
            raise ValueError(f"No window matching {window_title!r}")
        bbox = (target_win.left, target_win.top, target_win.left + target_win.width, target_win.top + target_win.height)
        origin_x, origin_y = target_win.left, target_win.top
        img = ImageGrab.grab(bbox=bbox, all_screens=True)
    elif region.strip():
        parts = [int(p.strip()) for p in region.split(",")]
        if len(parts) != 4:
            raise ValueError("region must be 'x,y,w,h'")
        rx, ry, rw, rh = parts
        origin_x, origin_y = rx, ry
        img = ImageGrab.grab(bbox=(rx, ry, rx + rw, ry + rh), all_screens=True)
    elif monitor is not None:
        if monitor == 0:
            img = ImageGrab.grab(all_screens=True)
        else:
            mons = _list_monitors()
            idx = int(monitor) - 1
            if idx < 0 or idx >= len(mons):
                raise ValueError(f"Monitor {monitor} not found (available: 1..{len(mons)})")
            bbox = mons[idx]
            origin_x, origin_y = bbox[0], bbox[1]
            img = ImageGrab.grab(bbox=bbox, all_screens=True)
    else:
        img = gui_libs.pyautogui().screenshot()

    if grid:
        img = _draw_coord_grid(img.convert("RGB"), origin_x=origin_x, origin_y=origin_y)

    if max_width and int(max_width) > 0 and img.width > int(max_width):
        ratio = int(max_width) / float(img.width)
        new_h = max(1, int(img.height * ratio))
        img = img.resize((int(max_width), new_h), PILImage.Resampling.LANCZOS)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
    fmt = "jpeg" if str(img_format).lower() == "jpeg" else "png"
    ext = "jpg" if fmt == "jpeg" else "png"
    out = SHOTS_DIR / f"screen_{stamp}.{ext}"
    if fmt == "jpeg":
        img.convert("RGB").save(out, format="JPEG", quality=max(30, min(int(quality), 95)))
    else:
        img.save(out, format="PNG")
    return Image(path=str(out), format=fmt)


@mcp.tool(annotations=RO, structured_output=False)
def get_screen_info() -> str:
    """Get screen resolution and current mouse cursor position."""
    try:
        pg = gui_libs.pyautogui()
    except RuntimeError as exc:
        return f"UNAVAILABLE: {exc}"
    w, h = pg.size()
    x, y = pg.position()
    return f"resolution: {w}x{h}\ncursor: {x},{y}\nprimary_screen_bounds: {pg.onScreen(x, y)}"


# --------------------------------------------------------------------------
# Mouse
# --------------------------------------------------------------------------


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def mouse_move(x: int, y: int, duration: float = 0.25) -> str:
    """Move the mouse cursor to an absolute screen coordinate."""
    _require_session()
    pg = gui_libs.pyautogui()
    w, h = pg.size()
    x = max(0, min(int(x), w - 1))
    y = max(0, min(int(y), h - 1))
    pg.moveTo(x, y, duration=max(0.0, float(duration)))
    _log("mouse_move", f"to {x},{y}")
    return f"cursor now at {x},{y} (screen {w}x{h})"


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def mouse_click(
    x: int | None = None,
    y: int | None = None,
    button: Literal["left", "right", "middle"] = "left",
    clicks: int = 1,
    double: bool = False,
) -> str:
    """Click the mouse at an optional coordinate (defaults to current position).

    Args:
        x: Screen X, or None to click where the cursor already is.
        y: Screen Y, or None to click where the cursor already is.
        button: Which mouse button.
        clicks: Number of clicks.
        double: Set true for a double-click.
    """
    _require_session()
    pg = gui_libs.pyautogui()
    if x is not None and y is not None:
        pg.moveTo(int(x), int(y), duration=0.15)
    pg.click(button=button, clicks=int(clicks), double=bool(double), interval=0.08)
    pos = pg.position()
    _log("mouse_click", f"button={button} clicks={clicks} at {pos[0]},{pos[1]}")
    return f"clicked {button} at {pos[0]},{pos[1]}"


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def mouse_drag(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    button: Literal["left", "right", "middle"] = "left",
    duration: float = 0.6,
) -> str:
    """Press, drag and release the mouse between two coordinates."""
    _require_session()
    pg = gui_libs.pyautogui()
    pg.moveTo(int(start_x), int(start_y), duration=0.15)
    pg.dragTo(int(end_x), int(end_y), duration=max(0.1, float(duration)), button=button)
    _log("mouse_drag", f"({start_x},{start_y}) -> ({end_x},{end_y}) button={button}")
    return f"dragged ({start_x},{start_y}) -> ({end_x},{end_y})"


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def mouse_scroll(clicks: int, x: int | None = None, y: int | None = None) -> str:
    """Scroll the mouse wheel. Positive clicks scroll up, negative scrolls down."""
    _require_session()
    pg = gui_libs.pyautogui()
    if x is not None and y is not None:
        pg.moveTo(int(x), int(y), duration=0.1)
    pg.scroll(int(clicks))
    _log("mouse_scroll", f"clicks={clicks}")
    return f"scrolled {clicks} clicks"


# --------------------------------------------------------------------------
# Keyboard
# --------------------------------------------------------------------------

_KEY_ALIASES = {
    "enter": "enter",
    "return": "enter",
    "esc": "escape",
    "escape": "escape",
    "tab": "tab",
    "space": "space",
    "backspace": "backspace",
    "delete": "delete",
    "del": "delete",
    "insert": "insert",
    "home": "home",
    "end": "end",
    "pageup": "pageup",
    "pagedown": "pagedown",
    "up": "up",
    "down": "down",
    "left": "left",
    "right": "right",
    "win": "win",
    "cmd": "command",
    "ctrl": "ctrl",
    "control": "ctrl",
    "alt": "alt",
    "shift": "shift",
}


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def type_text(text: str, use_clipboard: bool = True, press_enter: bool = False) -> str:
    """Type text into the focused window.

    Args:
        text: The text to type.
        use_clipboard: Paste via clipboard (fast, supports unicode/emoji).
        press_enter: Press Enter afterwards.
    """
    _require_session()
    pg = gui_libs.pyautogui()
    _log("type_text", f"len={len(text)} clipboard={use_clipboard}")
    if use_clipboard:
        previous = None
        try:
            previous = pyperclip.paste()
        except Exception:
            previous = None
        pyperclip.copy(text)
        pg.hotkey("ctrl", "v")
        time.sleep(0.25)
        if previous is not None:
            try:
                pyperclip.copy(previous)
            except Exception:
                pass
    else:
        pg.typewrite(text, interval=0.01)
    if press_enter:
        pg.press("enter")
    return f"typed {len(text)} characters" + (" + enter" if press_enter else "")


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def press_key(key: str) -> str:
    """Press a key or key combination.

    Accepts single keys ("enter", "esc", "f5", "a") or combos ("ctrl+c",
    "ctrl+shift+t", "alt+tab").
    """
    _require_session()
    pg = gui_libs.pyautogui()
    raw = key.strip()
    _log("press_key", raw)
    if "+" in raw:
        parts = [p.strip().lower() for p in raw.split("+") if p.strip()]
        mapped = [_KEY_ALIASES.get(p, p) for p in parts]
        pg.hotkey(*mapped)
        return f"pressed hotkey: {raw} -> {mapped}"
    single = _KEY_ALIASES.get(raw.lower(), raw.lower())
    pg.press(single)
    return f"pressed key: {raw} -> {single}"


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def clipboard(action: Literal["get", "set"], text: str = "") -> str:
    """Read or write the Windows clipboard.

    Args:
        action: "get" to read, "set" to write.
        text: Text to write when action is "set".
    """
    if action == "get":
        value = pyperclip.paste()
        if value:
            _tools_productivity.record_clipboard_entry(value, source="get")
        return value if value else "(clipboard empty)"
    pyperclip.copy(text)
    _tools_productivity.record_clipboard_entry(text, source="set")
    _log("clipboard_set", f"len={len(text)}")
    return f"OK: clipboard set ({len(text)} chars)"


# --------------------------------------------------------------------------
# Windows
# --------------------------------------------------------------------------


@mcp.tool(annotations=RO, structured_output=False)
def list_windows(title_filter: str = "") -> str:
    """List visible top-level windows, optionally filtered by title text."""
    _require_session()
    try:
        gwx = gui_libs.pygetwindow()
    except RuntimeError as exc:
        return f"UNAVAILABLE: {exc}"
    needle = title_filter.lower().strip()
    scope = security.get_access_scope()
    filter_by_apps = scope["mode"] in ("app", "combined") and bool(scope["allowed_apps"])
    rows = []
    for win in gwx.getAllWindows():
        if not win.title:
            continue
        if filter_by_apps and not security.app_is_allowed(win.title, scope["allowed_apps"]):
            continue
        if needle and needle not in win.title.lower():
            continue
        try:
            active = "ACTIVE" if win.isActive else ""
        except Exception:
            active = ""
        rows.append(f"handle=0x{win._hWnd:08X}  {active:6s}  {win.title}")
    if not rows:
        return "No matching windows."
    return "\n".join(rows[:200])


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def focus_window(title_filter: str) -> str:
    """Bring a window to the foreground by matching part of its title."""
    _require_session()
    try:
        gwx = gui_libs.pygetwindow()
    except RuntimeError as exc:
        return f"UNAVAILABLE: {exc}"
    needle = title_filter.lower().strip()
    for win in gwx.getAllWindows():
        if win.title and needle in win.title.lower():
            try:
                if win.isMinimized:
                    win.restore()
                win.activate()
                _log("focus_window", win.title)
                return f"focused: {win.title}"
            except Exception as exc:
                return f"ERROR activating {win.title}: {exc}"
    return f"ERROR: no window matching {title_filter!r}"


@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
def close_window(title_filter: str) -> str:
    """Close a window by matching part of its title."""
    _require_session()
    try:
        gwx = gui_libs.pygetwindow()
    except RuntimeError as exc:
        return f"UNAVAILABLE: {exc}"
    needle = title_filter.lower().strip()
    for win in gwx.getAllWindows():
        if win.title and needle in win.title.lower():
            title = win.title
            try:
                win.close()
                _log("close_window", title)
                return f"closed: {title}"
            except Exception as exc:
                return f"ERROR closing {title}: {exc}"
    return f"ERROR: no window matching {title_filter!r}"


# Register Fase 3, Fase 4 & Fase 5 modular tools
_tools_files_ext.register(mcp)
_tools_jobs.register(mcp)
_tools_productivity.register(mcp)
_tools_uia.register(mcp)
_tools_window_ext.register(mcp)
_tools_power_sys.register(mcp)
_tools_browser.register(mcp)
_tools_git.register(mcp)


# --------------------------------------------------------------------------
# MCP Resources & Prompts (F-507)
# --------------------------------------------------------------------------


@mcp.resource("pc://system/summary")
def resource_system_summary() -> str:
    """Live snapshot of Windows OS, CPU, RAM, and disk usage."""
    return get_system_info()


@mcp.resource("pc://memory")
def resource_memory() -> str:
    """Persistent cross-session memory (`memory.md`)."""
    mp = BASE_DIR / Path(str(cfg.get("features.memory_file", "memory.md") or "memory.md")).name
    return mp.read_text(encoding="utf-8", errors="replace") if mp.exists() else "(memory.md is empty)"


@mcp.resource("pc://logs/recent")
def resource_recent_logs() -> str:
    """Latest 40 entries from the mutation audit log."""
    if not ACTION_LOG.exists():
        return "(no audit log entries yet)"
    lines = ACTION_LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    return "\n".join(lines[-40:])


@mcp.prompt()
def daily_health_check() -> str:
    """Prompt template to inspect PC health, disk space, battery, and recent agent logs."""
    return (
        "Check this Windows PC's health: call get_system_info, get_battery_info, "
        "and read pc://logs/recent. Summarize CPU/RAM/disk headroom, battery status, "
        "and flag any errors or unusual activity."
    )


@mcp.prompt()
def safe_workspace_cleanup(folder: str = "") -> str:
    """Prompt template to inspect a folder and propose safe cleanup actions before deleting."""
    target = folder.strip() or str(Path.home() / "Downloads")
    return (
        f"Inspect {target} with list_directory. Group files by type/size, identify large "
        "or duplicate installers/archives, and propose a cleanup plan before calling move_path or delete_path."
    )

# --------------------------------------------------------------------------
# ASGI assembly: Streamable HTTP (/mcp) + SSE (/sse) on one port
# --------------------------------------------------------------------------


class BearerTokenMiddleware:
    """Optional shared-secret gate (only active when GEMINI_AGENT_TOKEN is set).

    Accepts the token in any of these ways, because different MCP clients
    support different mechanisms:

      1. Authorization header  ->  "Authorization: Bearer <token>"
      2. Query string          ->  "https://host/mcp?token=<token>"
      3. Path prefix           ->  "https://host/<token>/mcp"

    Option 3 exists because Gemini's connector may not forward custom headers
    or query strings when it appends the MCP path to the configured URL.
    """

    def __init__(self, app, token: str):
        self.app = app
        self.token = token

    def _extract(self, scope) -> str | None:
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}

        auth = headers.get("authorization", "").strip()
        if auth.lower().startswith("bearer "):
            return auth[7:].strip()
        if headers.get("x-api-key"):
            return headers["x-api-key"].strip()

        query = scope.get("query_string", b"").decode()
        for part in query.split("&"):
            if part.startswith("token="):
                return part[6:]
            if part.startswith("access_token="):
                return part[13:]

        return None

    def _strip_token_prefix(self, scope) -> None:
        """Remove a leading /<token> segment so the inner app sees /mcp."""
        path = scope.get("path", "")
        parts = path.strip("/").split("/")
        if parts and parts[0] == self.token:
            new_path = "/" + "/".join(parts[1:])
            scope["path"] = new_path or "/"
            raw_path = scope.get("raw_path")
            if raw_path:
                scope["raw_path"] = raw_path.replace(
                    ("/" + self.token).encode(), b"", 1
                )

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # The health endpoint stays open so monitoring can always reach it.
        # It exposes no data beyond tool count and auth mode.
        if scope.get("path", "").rstrip("/") in ("/health", ""):
            await self.app(scope, receive, send)
            return

        supplied = self._extract(scope)

        # token embedded in the path: /<token>/mcp
        if supplied is None:
            parts = scope.get("path", "").strip("/").split("/")
            if parts and hmac.compare_digest(parts[0], self.token):
                supplied = self.token
                self._strip_token_prefix(scope)

        if not supplied or not hmac.compare_digest(supplied, self.token):
            response = JSONResponse(
                {
                    "error": "unauthorized",
                    "hint": "Provide the token as 'Authorization: Bearer <token>', "
                    "'?token=<token>', or as a path prefix '/<token>/mcp'.",
                },
                status_code=401,
            )
            await response(scope, receive, send)
            return

        await self.app(scope, receive, send)


def build_app() -> Starlette:
    http_app = mcp.streamable_http_app()
    sse_app = mcp.sse_app()

    async def health(_request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "ok",
                "server": "WindowsPCAgent",
                "transports": ["/mcp (streamable http)", "/sse (sse)"],
                "auth": "bearer-token" if MCP_TOKEN else "none",
                "tools": len(mcp._tool_manager._tools),
                "tools_visible": sum(1 for t in mcp._tool_manager._tools if security.effective_policy(t) != "deny"),
                "mcp_version": MCP_VERSION,
                "python": sys.executable,
            }
        )

    routes = [*http_app.routes, *sse_app.routes, Route("/health", health, methods=["GET"])]
    app = Starlette(routes=routes, lifespan=http_app.router.lifespan_context)
    if MCP_TOKEN:
        app = BearerTokenMiddleware(app, MCP_TOKEN)
    return app


if __name__ == "__main__":
    app = build_app()
    print(f"WindowsPCAgent listening on http://{HOST}:{PORT}", flush=True)
    print(f"  streamable http : http://{HOST}:{PORT}/mcp", flush=True)
    print(f"  sse             : http://{HOST}:{PORT}/sse", flush=True)
    print(f"  health          : http://{HOST}:{PORT}/health", flush=True)
    print(f"  auth            : {'bearer token' if MCP_TOKEN else 'NONE (open endpoint)'}", flush=True)
    uvicorn.run(app, host=HOST, port=PORT, log_level="info", access_log=False)
