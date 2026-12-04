"""T5: the non-GUI surface on POSIX — files, jobs, git, shells, guardrails.

These run on any host because they go through the seam's fake backend or call
pure functions. The Windows-specific assertions in `test_guardrails.py` stay
where they are; this file proves the POSIX side exists at all, which before T5
it did not.
"""

from __future__ import annotations

import os
import sys
import subprocess
from pathlib import Path

import pytest

BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

import config  # noqa: E402
import security  # noqa: E402


# ---------------------------------------------------------------------------
# Per-OS protected paths
# ---------------------------------------------------------------------------


def test_windows_keeps_its_three_system_entries():
    """The Windows list must stay byte-identical: existing installs depend on it."""
    entries = config.default_path_denylist("windows")
    assert entries[:3] == [
        "C:\\Windows\\System32",
        "C:\\Program Files",
        "C:\\Program Files (x86)",
    ]


@pytest.mark.parametrize("platform", ["linux", "macos"])
def test_posix_protects_its_own_system_directories(platform):
    entries = config.default_path_denylist(platform)
    assert any(entry.startswith("/") for entry in entries), (
        "a POSIX host with no absolute entries protects nothing"
    )
    assert not any(entry.startswith("C:\\") for entry in entries)


def test_the_portable_entries_apply_everywhere():
    for platform in ("windows", "linux", "macos"):
        entries = config.default_path_denylist(platform)
        for needle in (".git", ".ssh", "secret-token.txt"):
            assert needle in entries, f"{needle} missing on {platform}"


def test_a_posix_system_directory_is_refused_with_the_windows_message_shape(
    monkeypatch, tmp_path
):
    """Same refusal wording on every platform, only the path differs."""
    monkeypatch.setenv("AGENT_PLATFORM", "linux")
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    config.load(force=True)

    ok, message = security.check_path_access("/etc/passwd")
    assert ok is False
    assert message.startswith("ERROR: Access denied")
    assert "denylist" in message


def test_the_command_denylist_speaks_each_platform(tmp_path, monkeypatch):
    assert any("diskpart" in pat for pat in config.default_command_denylist("windows"))
    posix = config.default_command_denylist("linux")
    assert any("mkfs" in pat for pat in posix)
    assert any("diskpart" in pat for pat in posix), (
        "a Windows command pasted into a POSIX host should still be refused"
    )


# ---------------------------------------------------------------------------
# Shells
# ---------------------------------------------------------------------------


def test_a_missing_posix_shell_is_unavailable_not_a_crash():
    from agent_platform.linux import Backend

    backend = Backend()
    result = backend.resolve_shell("this-shell-does-not-exist")
    assert isinstance(result, __import__("agent_platform").Unavailable)
    assert result.message().startswith("UNAVAILABLE:")


def test_the_default_shell_comes_from_the_platform():
    from agent_platform.linux import Backend
    from agent_platform.macos import Backend as MacBackend

    assert Backend().resolve_shell("") == "sh"
    assert MacBackend().resolve_shell("") == "zsh"


def test_powershell_is_refused_on_a_posix_host():
    from agent_platform.linux import Backend

    result = Backend().resolve_shell("powershell")
    assert not isinstance(result, str)
    assert "powershell" in result.message()


# ---------------------------------------------------------------------------
# Processes and jobs
# ---------------------------------------------------------------------------


def test_posix_lists_processes_through_psutil():
    from agent_platform.linux import Backend

    out = Backend().list_processes("python")
    assert isinstance(out, str)
    assert "No matching processes." in out or "total shown" in out


def test_killing_a_pid_that_is_gone_reports_it_plainly():
    from agent_platform.linux import Backend

    out = Backend().kill_process(999_999, force=True)
    assert isinstance(out, str)
    assert out.startswith("exit=")
    assert "No process" in out


def test_a_stale_running_job_is_settled_after_a_restart(monkeypatch, tmp_path):
    """A record left `running` by a dead process must not report as running."""
    import tools.jobs as jobs

    jobs_file = tmp_path / "jobs.json"
    monkeypatch.setattr(jobs, "JOBS_FILE", jobs_file)
    security._write_json_atomic(
        jobs_file,
        [
            {"id": "job_dead", "pid": 999_999, "status": "running"},
            {"id": "job_done", "pid": 1, "status": "done"},
        ],
    )

    settled = jobs.reconcile_stale_jobs()

    assert settled == 1
    items = security._read_json_retry(jobs_file, [])
    dead = next(i for i in items if i["id"] == "job_dead")
    assert dead["status"] == "unknown"
    assert "not watching" in dead["note"]
    assert next(i for i in items if i["id"] == "job_done")["status"] == "done"


def test_windows_creation_flags_no_longer_appear_outside_the_backend():
    """T5's structural rule: the seam is the only place OS flags exist."""
    offenders = []
    for path in BASE_DIR.rglob("*.py"):
        rel = path.relative_to(BASE_DIR)
        if rel.parts[0] in {".venv", "agent_platform", "tests"}:
            continue
        if rel.name == "conftest.py":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for needle in ("CREATE_NO_WINDOW", "CREATE_NEW_CONSOLE", "taskkill", "os.startfile"):
            if needle in text:
                offenders.append(f"{rel}: {needle}")
    assert offenders == [], f"OS-specific calls leaked out of the seam: {offenders}"


# ---------------------------------------------------------------------------
# Git
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    subprocess.run(["git", "--version"], capture_output=True).returncode != 0,
    reason="git not installed",
)
def test_git_tools_work_against_a_real_repository(tmp_path):
    from tools import git_tools

    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, env=env)
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")

    rc, out = git_tools._run_git(str(repo), ["status", "--short"])
    assert rc == 0
    assert "a.txt" in out
