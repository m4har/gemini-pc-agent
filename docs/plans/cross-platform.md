# Plan: Cross-platform support (macOS, Linux)

Status: **decided**. Ready for `/to-spec` → `/to-tickets`.
Evidence: code audit in **Appendix A**; primary-source portability report at `docs/research/cross-platform-support.md`.

## Decisions

| # | Decision | Choice |
|---|---|---|
| 1 | Parity target | **Core portable, GUI best-effort.** Shell, files, jobs, git, browser, MCP hub, metrics, autostart work on all three OSes. GUI tools work where the OS permits, and report `UNAVAILABLE` where it does not. |
| 2 | Wayland | **X11 only.** Wayland sessions get `UNAVAILABLE: Wayland session detected; run under XWayland or log in to an X11 session.` No portal/`ydotool` work. |
| 3 | `psutil` | **Add it.** Replaces three hand-rolled Win32 blocks and supplies metrics, process list, and battery on all three OSes. |
| 4 | Launchers | **POSIX shell scripts** alongside the existing `.ps1`/`.cmd` set: `setup.sh`, `start.sh`, `stop.sh`, `status.sh`. |
| 5 | Windows baseline | **Windows stays the reference.** No Windows behaviour changes, so the fork can still pull from upstream `AmajinXLab/gemini-pc-agent`. |

## Problem

Windows coupling is structural, not cosmetic. Six kinds, each with a different fix:

1. **The server cannot import on Linux.** `server.py:31` runs `import pygetwindow`, which hits `raise NotImplementedError("PyGetWindow currently does not support Linux")` at `pygetwindow/__init__.py:337-343`. On macOS the import needs `Quartz` (pyobjc, not in `requirements.txt`) and still exports no `getAllWindows`. `server.py:30`'s `import pyautogui` imports `Xlib` and evaluates `Display(os.environ['DISPLAY'])` at module load, so it raises `KeyError: 'DISPLAY'` on headless *and* on Wayland-only sessions. **Lazy imports are a blocker, not a cleanup.**
2. **A session gate that can never pass.** `_require_session` (`server.py:230-267`) runs `from ctypes import wintypes` *before* its `try` block. That import raises `ValueError: _type_ 'v' is not supported` on non-Windows (bpo-16396), so the gate is a hard crash, and it guards eleven tools.
3. **Win32 calls inline in tool bodies.** `ctypes.windll` for session id, memory, monitors, battery, volume, lock. `ctypes.windll` is only assigned under `if _os.name == "nt"`, so every call is an `AttributeError` at call time. `tools/power_sys.py` is entirely Win32.
4. **PowerShell as the only shell.** `run_command`, `start_job`, admin rerun, templates, tasks, start/stop/restart, autostart all spawn `powershell.exe` or `cmd /d /c`.
5. **Hardcoded Windows paths.** `C:\Program Files\Tailscale\tailscale.exe`, `%APPDATA%\...\Startup\*.lnk`, `C:\Windows\System32` in the denylist, `disk_usage("C:\\")`.
6. **Windows-only distribution.** `*.ps1` + `*.cmd` entrypoints, `.venv\Scripts\python.exe`, WMI spawns, `Get-NetTCPConnection`.

The 54 MCP tool *contracts* are sound and do not change. Only their backends move.

## Solution

One platform seam; every OS-specific call routes through it.

```
server.py / tools/*.py / admin.py / watchdog.py
        │  never import ctypes, pygetwindow, or an OS binary directly
        ▼
   agent_platform/              ← the single seam
   __init__.py   selects backend at import, exposes `b`
   base.py       Protocol: the OS surface
   windows.py    current behaviour, moved verbatim
   macos.py      Quartz / AppKit / osascript
   linux.py      X11 via xlib, AT-SPI, sysfs, pactl
   caps.py       Capability probe results
```

Selection: `AGENT_PLATFORM` env override, else `sys.platform`. Every probe returns a `Capability` (available / unavailable + reason) instead of raising, so a partial host degrades to a clear message rather than a 500.

MCP tools keep their names, arguments, and return strings. Where a capability cannot exist, the tool returns `UNAVAILABLE: <why> <what to grant>`.

## Backend matrix

| Capability | Windows (unchanged) | macOS | Linux (X11) | Parity |
|---|---|---|---|---|
| Shell | PowerShell/cmd | `zsh -lc` (**`-lc` required**: launchd PATH is 4 entries) | `$SHELL -lc` | full |
| Screenshot | `ImageGrab` | `screencapture -x`; per-monitor needs `-D n` (`all_screens` is silently ignored on Darwin) | `scrot`/`import` | **needs-consent** (Screen Recording) / full X11 |
| Mouse/keyboard | pyautogui | pyobjc `CGEventPost` | pyautogui + xlib | **needs-consent** (Accessibility; failure is a *silent no-op*) / full X11 |
| Clipboard (text) | pyperclip | `pbcopy`/`pbpaste` | `xclip`/`wl-clipboard` | full, **no TCC** |
| Clipboard (images) | — | verified roundtrip, no TCC | `xclip` | full |
| Windows | pygetwindow | NSWorkspace: enum + focus + quit | `wmctrl`/`xdotool` | **partial** on macOS (titles need Screen Recording; per-window close/move/resize need Accessibility) / full X11 |
| UI inspection | UIA via PowerShell | AX tree | AT-SPI | macOS needs-consent (usable); Linux **partial**; both **out of scope** |
| Power/battery | `GetSystemPowerStatus` | `psutil` + `pmset` | `psutil` + sysfs | full |
| Prevent sleep | `SetThreadExecutionState` | IOKit `IOPMAssertionCreateWithName` (dies with process — better than `caffeinate`) | `systemd-inhibit` | full |
| Volume | VK keys | `osascript set volume` | `pactl`/`amixer` | full |
| Lock | `LockWorkStation` | **no supported API**: `pmset displaysleepnow` + `sysadminctl -screenLock status` | `loginctl lock-session` | **partial** on macOS / full X11 |
| Metrics | Win32 counters | `psutil` | `psutil` | full |
| Processes | `tasklist`/`taskkill` | `psutil` | `psutil` | full |
| Autostart | Start Menu `.lnk` | LaunchAgent plist | `.desktop` in `~/.config/autostart` | full |
| Notifications | PowerShell toast | `osascript` | `notify-send` | full, **no TCC** |
| Tunnel binaries | hardcoded | `shutil.which` + app bundle | `shutil.which` | full |

## Hard constraints from research

OS properties, not gaps in this codebase. They shape the seam's contract.

1. **macOS TCC is three separate grants with three failure modes.** Screen Recording (silent empty/failed capture, absent window titles), Accessibility (`CGEventPost` succeeds silently and moves nothing), Automation (Apple Events error `-1743`). Grants are per-binary and **cannot be scripted**; the tool must print the resolved executable path so the user can find the row in System Settings.
2. **Never treat a silent no-op as success.** Input injection gates on `AXIsProcessTrustedWithOptions` before acting. Without it the model retries forever.
3. **Retina coordinate spaces differ.** Capture reports pixels (3360×2100), pyautogui reports points (1680×1050). The capture side must return **point** coordinates so screenshot-derived bboxes and clicks share one space. Per-display scale; never one global factor.
4. **Wayland detection** uses `XDG_SESSION_TYPE` and `XDG_SESSION_DESKTOP` (set by `pam_systemd(8)`), plus `WAYLAND_DISPLAY`. AT-SPI inspection and clipboard still work there.
5. **Every Linux capability is probed, never assumed** (`shutil.which`, `/sys` presence, D-Bus). Missing binary becomes `UNAVAILABLE: <binary> not found`.
6. **`ctrl+v` is hardcoded** at `server.py:956`; macOS needs `cmd`. That breaks `type_text(use_clipboard=True)` wholesale.

## Phases

Each phase ships alone and leaves Windows byte-identical.

**P0 — Import health + seam.** Lazy-import `pyautogui`/`pygetwindow` behind the platform module so `import server` succeeds on all three OSes. Add `agent_platform/` with `base.py` Protocol and `windows.py` holding the current code moved verbatim. Repoint `server.py`, `tools/power_sys.py`, `admin.py`, `watchdog.py`. Rewrite `_require_session` to check "is there a usable desktop" per OS instead of Win32 session ids. Windows tests stay green.

**P1 — Portable core, no GUI.** Shell selection (`shell` param accepts `sh`/`bash`/`zsh` on POSIX; default `$SHELL`; **always `-lc`** because a launchd-started process sees only `/usr/bin:/bin:/usr/sbin:/sbin`), subprocess flags behind the seam, venv python discovery (`.venv/bin/python`), tunnel binary discovery via `shutil.which` **plus** the macOS app-bundle path, per-OS path defaults, `psutil` (pinned) for metrics/processes/battery, disk roots per OS, denylist expressed as paths not `C:\` literals. Server starts and every non-GUI tool works.

**P2 — Files, jobs, git, browser, MCP hub.** Already portable Python. Remove `creationflags` assumptions, fix tests that assert Windows output shapes.

**P3 — GUI backends, in dependency order.** (a) Clipboard text + images (no TCC anywhere, cheapest win). (b) Screenshot, reporting **point** coordinates and per-display scale so clicks and bboxes share one space. (c) Window enumeration/focus only (needs no grant beyond Screen Recording for titles). (d) Input injection, gated on `AXIsProcessTrustedWithOptions` with the resolved executable path in the refusal message. (e) Window move/resize/close (needs Accessibility). Wayland and macOS-without-consent detect and return `UNAVAILABLE` with the exact grant to make.

**P4 — Capability reporting.** `get_system_info` and a new `pc://platform` resource report which capabilities are live with reasons, so the model adapts instead of retrying a dead tool.

**P5 — Distribution.** `setup.sh`, `start.sh`, `stop.sh`, `status.sh`, plus a LaunchAgent and a systemd user unit for autostart. Mirrors the `.ps1` set; does not replace it.

## Testing

The seam is the test surface. Tools get tested once against a fake backend, proving the tool contract; each OS backend gets a thin test asserting the right OS call is constructed. No tool test should know which OS it runs on.

Existing `tests/` run against the Windows backend today and stay as the Windows regression suite. Tests that hardcode Windows output (`test_phase6a.py:123` asserts `C:\Windows\win.ini`; `test_phase5.py:73` expects `hostname:`) need their assertions split from their behaviour checks.

## Dependency changes

`requirements.txt` becomes `requirements.txt` (portable: `mcp`, `uvicorn`, `starlette`, `sse-starlette`, `PyJWT`, `cryptography`, `pyperclip`, `pillow`, `playwright`, `psutil`) plus `requirements-windows.txt` (`pywin32`, `PyGetWindow`) and `requirements-macos.txt` (`pyobjc-core`, `pyobjc-framework-Quartz`, `pyobjc-framework-ApplicationServices`). `pyautogui` moves behind the platform module: it is optional everywhere and must not be a hard import.

## Out of scope

Wayland input and window control; UI-inspection parity on macOS/Linux; rewriting the dashboard frontend; changing tool names or argument shapes; new capabilities Windows lacks; PyPI publishing; any change to Windows runtime behaviour.

## Appendix A — Windows coupling

Class: A = works unchanged, B = same library different call, C = needs a new backend, D = not portable without platform-privileged APIs or consent.

### Blocks startup

| File:line | Mechanism | Why it fails | Class |
|---|---|---|---|
| `server.py:30` | `import pyautogui` | `_pyautogui_x11.py:9,167` evaluates `Display(os.environ['DISPLAY'])` at import → `KeyError` headless/Wayland | C |
| `server.py:31` | `import pygetwindow` | `__init__.py:337-343` raises `NotImplementedError` on Linux; macOS branch needs `Quartz`, exports no `getAllWindows` | C/D |
| `server.py:238` | `from ctypes import wintypes` | `ValueError: _type_ 'v'` on POSIX (bpo-16396); runs before the `try` at L245 | D |

### By file

| File:line | Coupling | Class |
|---|---|---|
| `server.py:240-248` | `ProcessIdToSessionId`, `win32ts.WTSGetActiveConsoleSessionId` | D |
| `server.py:261` | pyautogui screenshot as liveness probe (macOS needs Screen Recording grant; false negative) | B |
| `server.py:280,299-311` | `shell` Literal is Windows-only; `cmd /d /c`, `powershell.exe -ExecutionPolicy Bypass` | C |
| `server.py:321,402,432` | `creationflags=CREATE_NO_WINDOW` (harmless via `getattr`, meaningless) | A |
| `server.py:349-364` | `GlobalMemoryStatusEx` + Win32 struct ABI | C |
| `server.py:369` | `disk_usage("C:\\")` | B |
| `server.py:386` | `USERNAME` / `SESSIONNAME` env vars | B |
| `server.py:397` | `tasklist /FO CSV /NH` | C |
| `server.py:424` | `taskkill /PID /T /F` — tree-kill has no direct analogue | C |
| `server.py:451` | `shlex.split(posix=False)` Windows quoting rules | B |
| `server.py:459` | `os.startfile` is Windows-only | C |
| `server.py:705,712,719` | `wintypes`, `WINFUNCTYPE`, `EnumDisplayMonitors` | D |
| `server.py:766-791` | `ImageGrab(all_screens=True)`, pygetwindow bounds | C |
| `server.py:815-817` | pyautogui size/position | B |
| `server.py:829-900` | mouse tools — pyautogui | B |
| `server.py:956` | `hotkey("ctrl","v")` hardcoded (macOS uses `cmd`) | B |
| `server.py:997-1012` | clipboard via pyperclip | A |
| `server.py:1028-1083` | window tools, `win._hWnd` leaked in output | C |
| `server.py:1102-1105` | `pc://system/summary` labelled "Windows OS" | A |
| `tools/uia.py` | UIA via embedded PowerShell script | C |
| `tools/window_ext.py:18-23,80-94` | pygetwindow; `snap_left/right` computes `h-40` taskbar offset | C |
| `tools/power_sys.py` (whole file) | `SetThreadExecutionState`, `GetSystemPowerStatus`, `keybd_event`, `LockWorkStation` | C |
| `tools/productivity.py:57-80` | Windows toast via PowerShell | C |
| `admin.py:251-306` | `GetSystemTimes`, `GlobalMemoryStatusEx`, `C:\ D:\ E:\` | C |
| `admin.py:345-351` | Start Menu `.lnk` autostart probe | C |
| `admin.py:1386-1414` | autostart toggle spawns `powershell.exe -File install-autostart.ps1` | C |
| `admin.py:1424` | `import pygetwindow` in `/api/apps/open` | C |
| `admin.py:1510-1573` | emergency stop + start/stop/restart via `start.ps1` | C |
| `admin.py:1323-1329` | rerun defaults to `shell="cmd"`/`"powershell"` | C |
| `watchdog.py:46-47` | hardcoded Tailscale/cloudflared exe paths | C |
| `watchdog.py:50-52,136-218` | creation flags, `.venv\Scripts\python.exe` | C |
| `watchdog.py:58-78` | `SIGBREAK`/CTRL_C shielding; POSIX needs `setsid` + `SIGHUP` ignore | B |
| `start.ps1:71,75,81,83-84` | venv path, `pythonw.exe`, tunnel exe paths | C |
| `start.ps1:131-138,390-408` | `Get-NetTCPConnection`, `Get-CimInstance Win32_Process`, `Stop-Process` | C |
| `start.ps1:347-374` | WMI `Invoke-CimMethod Win32_Process Create` | C |
| `new-token.ps1:33-40` | `Get-Acl`/`Set-Acl`; POSIX needs `chmod 600` | C |
| `setup.ps1:25` | `.venv\Scripts\python.exe` vs `.venv/bin/python` | B |
| `install-autostart.ps1`, `install-shortcuts.ps1` | `.lnk` via `WScript.Shell` COM | C |
| `Gemini Agent - *.cmd` | `.cmd` not executable on POSIX | C |
| `requirements.txt:22` | `pywin32==312` is Windows-only; unpinned `psutil` used optionally at `server.py:371` | C |

### Configuration, not code

`config.py:54-64` hardcodes `C:\Windows\System32`, `C:\Program Files`, `C:\Program Files (x86)` in `security.path_denylist`, and `config.py:97` defaults notifications to `windows`. Both become per-OS defaults at first run, then ordinary config the user can edit.
