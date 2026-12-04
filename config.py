"""
Thread-safe configuration loader/writer for Gemini PC Agent (F-001 / F-002).

Single source of truth: ``config.json`` in the project root.
- Cached by file mtime for zero-overhead hot-reload.
- Deep-merged with DEFAULT_CONFIG so newly added keys always have safe defaults.
- Atomic writes via temporary file + os.replace.
- Enforces non-negotiable security invariants:
    * admin.host MUST stay "127.0.0.1" (never exposed publicly)
    * admin.port MUST NOT collide with server.port or tunnel.target_port
"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
import threading
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"


def _platform_family() -> str:
    """The OS family the protected-path defaults are written for.

    Read from `AGENT_PLATFORM` first so a test can pin it, exactly like the
    backend selection in `agent_platform`. Kept local rather than importing the
    backend: `config` is imported by modules the backend itself imports.
    """
    override = os.environ.get("AGENT_PLATFORM", "").strip().lower()
    if override in {"windows", "macos", "linux"}:
        return override
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


# Entries that are directory *names* apply on every platform: they name a place
# no file tool should ever reach, wherever it is mounted.
_PORTABLE_DENYLIST: tuple[str, ...] = (
    ".git",
    ".ssh",
    "secret-token.txt",
    "admin-token.txt",
    "admin-totp.txt",
    "WSA-Data",
)

# Absolute-prefix entries are per-OS. Windows keeps the three it always had.
_DENYLIST_BY_OS: dict[str, tuple[str, ...]] = {
    "windows": (
        "C:\\Windows\\System32",
        "C:\\Program Files",
        "C:\\Program Files (x86)",
    ),
    "macos": (
        "/System",
        "/Library",
        "/private/var/db",
        "/usr/bin",
        "/usr/sbin",
    ),
    "linux": (
        "/etc",
        "/usr",
        "/boot",
        "/sys",
        "/proc",
        "/dev",
        "/var/lib",
    ),
}


def default_path_denylist(platform: str | None = None) -> list[str]:
    """The denylist a fresh install starts with on `platform`.

    Only the *default*: once `config.json` exists the list in it is what the
    user edits, and it is never rewritten behind their back.
    """
    family = (platform or _platform_family()).strip().lower()
    return [*_DENYLIST_BY_OS.get(family, ()), *_PORTABLE_DENYLIST]


# Windows-only: the destructive disk commands a Windows shell exposes.
_WINDOWS_COMMAND_DENYLIST: tuple[str, ...] = (
    "(?i)\\bdiskpart\\b",
    "(?i)\\bcipher\\s+/w",
    "(?i)\\bformat\\s+[a-z]:",
    "(?i)Remove-Item\\b.*-Recurse\\b.*[a-z]:\\\\($|\\s|[\"'])",
)

# POSIX-only: the same class of mistake, spelled the way POSIX spells it.
_POSIX_COMMAND_DENYLIST: tuple[str, ...] = (
    "(?i)\\bmkfs(\\.\\w+)?\\b",
    "(?i)\\bdd\\b.*\\bof=/dev/(sd|nvme|hd|vd|disk)",
    "(?i)\\brm\\s+(-[a-z]*[rf][a-z]*\\s+)+(/|/\\*|/usr|/etc|/boot|/home)(\\s|$)",
    "(?i)\\b(shutdown|reboot|halt|poweroff)\\b",
    "(?i)\\bchmod\\s+(-R\\s+)?777\\s+/(\\s|$)",
    "(?i):\\s*\\(\\s*\\)\\s*\\{.*:\\s*\\|\\s*:",
)


def default_command_denylist(platform: str | None = None) -> list[str]:
    """Regex denylist of commands a fresh install refuses to run."""
    family = (platform or _platform_family()).strip().lower()
    if family == "windows":
        return list(_WINDOWS_COMMAND_DENYLIST)
    return [*_POSIX_COMMAND_DENYLIST, *_WINDOWS_COMMAND_DENYLIST]


DEFAULT_CONFIG: dict[str, Any] = {
    "version": 1,
    "server": {
        "host": "127.0.0.1",
        "port": 8767,
        "session_idle_timeout": 1800,
        "max_output_chars": 50000,
    },
    "tunnel": {
        "mode": "tailscale",  # tailscale | cloudflare | none
        "target_port": 8767,
        "expose": "public",  # public (Funnel) | private (Tailscale Serve)
        "https_port": 443,  # Funnel/Serve port; change when something else owns 443
    },
    "auth": {
        "enabled": True,
        "token_file": "secret-token.txt",
    },
    "admin": {
        "enabled": True,
        "host": "127.0.0.1",  # NON-NEGOTIABLE: localhost only
        "port": 8768,
        "token_file": "admin-token.txt",
        "session_minutes": 120,
        "totp": False,
    },
    "security": {
        "default_policy": "allow",  # Fase 0 default preserves existing 23 tools; tightened in F2
        "tool_policy": {},
        "path_allowlist": [],
        "path_denylist": default_path_denylist(),
        "command_denylist_regex": default_command_denylist(),
        "rate_limit": {
            "per_minute": 60,
            "per_hour": 300,
            "per_day": 2000,
        },
        "require_approval": False,
        "approval_timeout_seconds": 300,
        "undo_enabled": True,
        "undo_max_snapshots": 20,
        "access_scope": {
            "mode": "full",  # full | project | app | combined
            "allowed_projects": [],
            "allowed_apps": [],
            "restrict_global_gui": True,
        },
    },
    "features": {
        "clipboard_history": True,
        "snapshot_gallery": True,
        "shots_max_files": 50,
        "prompt_library": True,
        "scheduled_tasks": True,
        "memory_file": "memory.md",
        "obsidian_export_dir": "",
        "tool_cache": True,
        "notifications": {
            "provider": "windows",  # none | ntfy | windows | telegram
            "topic": "",
        },
    },
    "logging": {
        "audit_max_bytes": 10485760,
        "record_tool_args": True,
        "record_tool_results": False,
        "record_duration": True,
    },
}

_lock = threading.RLock()
_cached_mtime: float | None = None
_cached_data: dict[str, Any] | None = None


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], val)
        else:
            merged[key] = copy.deepcopy(val)
    return merged


def _validate(cfg: dict[str, Any]) -> dict[str, Any]:
    """Enforce non-negotiable security & port invariants."""
    admin = cfg.setdefault("admin", {})
    server = cfg.setdefault("server", {})
    tunnel = cfg.setdefault("tunnel", {})

    # Both listeners accept only a literal address. A value the resolver turns
    # into "all interfaces" ("" or "*") is refused, because that is how an agent
    # ends up public by accident.
    def _literal_host(value: object, default: str, field: str) -> str:
        host = str(value or default).strip()
        if host in ("127.0.0.1", "localhost", "0.0.0.0", "::1", "::"):
            return host
        if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", host):
            return host
        raise ValueError(f"{field} ({host!r}) must be an IP address or localhost")

    server["host"] = _literal_host(server.get("host"), "127.0.0.1", "server.host")

    # The dashboard defaults to loopback and is never proxied through the
    # tunnel; widening it is an explicit, validated choice (admin.host).
    admin["host"] = _literal_host(admin.get("host"), "127.0.0.1", "admin.host")

    server_port = int(server.get("port", 8767))
    target_port = int(tunnel.get("target_port", server_port))
    admin_port = int(admin.get("port", 8768))

    if admin_port == server_port or admin_port == target_port:
        raise ValueError(
            f"admin.port ({admin_port}) cannot equal server.port ({server_port}) "
            f"or tunnel.target_port ({target_port})"
        )

    server["port"] = server_port
    tunnel["target_port"] = target_port
    admin["port"] = admin_port

    if tunnel.get("mode") not in ("tailscale", "cloudflare", "none"):
        tunnel["mode"] = "tailscale"

    scope = cfg.setdefault("security", {}).setdefault("access_scope", {})
    if scope.get("mode") not in ("full", "project", "app", "combined"):
        scope["mode"] = "full"

    return cfg


def ensure_exists(path: Path = CONFIG_FILE) -> Path:
    """Create config.json with defaults if missing."""
    with _lock:
        if not path.exists():
            save(copy.deepcopy(DEFAULT_CONFIG), path=path)
        return path


def load(path: Path = CONFIG_FILE, *, force: bool = False) -> dict[str, Any]:
    """Load config.json with mtime caching and deep-merged defaults."""
    global _cached_mtime, _cached_data
    with _lock:
        if path != CONFIG_FILE:
            raw = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
            return _validate(_deep_merge(DEFAULT_CONFIG, raw if isinstance(raw, dict) else {}))

        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = None

        if not force and _cached_data is not None and mtime == _cached_mtime:
            return copy.deepcopy(_cached_data)

        raw: dict[str, Any] = {}
        if mtime is not None:
            try:
                loaded = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(loaded, dict):
                    raw = loaded
            except (OSError, ValueError):
                raw = {}

        merged = _validate(_deep_merge(DEFAULT_CONFIG, raw))
        _cached_mtime = mtime
        _cached_data = merged
        return copy.deepcopy(merged)


def save(cfg: dict[str, Any], path: Path = CONFIG_FILE) -> dict[str, Any]:
    """Validate and atomically write config.json."""
    global _cached_mtime, _cached_data
    with _lock:
        validated = _validate(_deep_merge(DEFAULT_CONFIG, cfg))
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(validated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        if path == CONFIG_FILE:
            _cached_mtime = path.stat().st_mtime
            _cached_data = validated
        return copy.deepcopy(validated)


def get(dotted_key: str, default: Any = None, path: Path = CONFIG_FILE) -> Any:
    """Read a nested key using dot notation, e.g. ``get('admin.port')``."""
    cur: Any = load(path)
    for part in dotted_key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return default
    return cur


def set_value(dotted_key: str, value: Any, path: Path = CONFIG_FILE) -> dict[str, Any]:
    """Update a nested key using dot notation and persist atomically."""
    with _lock:
        cfg = load(path, force=True)
        parts = dotted_key.split(".")
        cur = cfg
        for part in parts[:-1]:
            if not isinstance(cur.get(part), dict):
                cur[part] = {}
            cur = cur[part]
        cur[parts[-1]] = value
        return save(cfg, path=path)


def get_redacted(path: Path = CONFIG_FILE) -> dict[str, Any]:
    """Return config safe for API responses (no raw token values)."""
    cfg = load(path)
    # Token files only hold filenames, never raw secrets, but mark status explicitly.
    auth_file = BASE_DIR / str(cfg.get("auth", {}).get("token_file", "secret-token.txt"))
    admin_file = BASE_DIR / str(cfg.get("admin", {}).get("token_file", "admin-token.txt"))
    cfg.setdefault("auth", {})["token_present"] = auth_file.exists() and bool(auth_file.read_text(encoding="utf-8-sig").strip())
    cfg.setdefault("admin", {})["token_present"] = admin_file.exists() and bool(admin_file.read_text(encoding="utf-8-sig").strip())
    return cfg
