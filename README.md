<p align="center">
  <img src="assets/banner.jpg" alt="Gemini PC Agent Banner" width="100%" />
</p>

# Gemini Web → PC Agent (Windows, macOS, Linux)

An **MCP (Model Context Protocol) server + offline-first Local Admin Dashboard** that lets **Gemini Web** (`gemini.google.com`) safely control your desktop PC: run shell commands, edit files, drive the mouse and keyboard, take screenshots, automate browsers, manage Git repositories, and bridge external MCP servers — all protected by granular security guardrails.

The same **54 tools** with the same names and arguments run on **Windows, macOS, and Linux**. Windows behaviour is unchanged; on the other two the agent uses the platform's own input APIs and tells you plainly when a capability is not available and how to enable it.

```
Gemini Web (gemini.google.com)                 Your Browser (localhost ONLY)
        │  HTTPS + Shared Secret                       │  http://127.0.0.1:8768
        ▼                                              ▼
Tailscale Funnel / Serve (or Cloudflare)       Local Admin Dashboard (admin.py)
        │  → http://127.0.0.1:8767                     │  (admin-token.txt + CSRF + TOTP)
        ▼                                              │
PC Agent (server.py — 54 MCP tools)  ◄── config.json ──► watchdog.py
        │                                                       (auto-restart + scheduler)
        ▼
Desktop Session + External MCP Hub (mcp_servers.json)
```

---

## Key Features

- **54 Built-in MCP Tools + 3 Resources + 2 Prompts**:
  - **Shell & Background Jobs**: `run_command` (PowerShell/cmd on Windows, `sh`/`bash`/`zsh` on POSIX), `start_job`, `get_job_output`, `list_jobs`, `stop_job`
  - **Files & Images**: `read_file` (line ranges + mtime cache), `edit_file` (partial patch), `write_file`, `read_image`, `list_directory`, `search_files`, `delete_path`, `move_path`
  - **Screen & Windows UI Automation**: `take_screenshot` (multi-monitor, region, window, coordinate grid overlay, JPEG/resize), `get_screen_info`, `inspect_ui`, `click_element`
  - **Mouse, Keyboard & Window Control**: `mouse_*`, `type_text`, `press_key`, `clipboard`, `clipboard_history`, `clipboard_image`, `list_windows`, `focus_window`, `close_window`, `wait_for_window`, `sleep_seconds`, `resize_move_window`, `set_window_state`
  - **Browser Automation (Playwright)**: `browser_open`, `browser_click`, `browser_type`, `browser_read`, `browser_screenshot`, `browser_close`
  - **Git & System Power**: `git_status`, `git_diff`, `git_branch`, `git_commit`, `get_system_info`, `list_processes`, `kill_process`, `open_application`, `prevent_sleep`, `get_battery_info`, `set_volume`, `lock_screen`
  - **Productivity**: `notify_user` (Windows Toast / macOS notification / `notify-send` on Linux / ntfy over HTTP), `memory_read`, `memory_write`
  - **MCP Resources**: `pc://system/summary`, `pc://memory`, `pc://logs/recent`
  - **MCP Prompts**: `daily_health_check`, `safe_workspace_cleanup`
- **Multi-App External MCP Hub**: Connect other MCP servers (`stdio`, `http`, or `sse` — e.g., Obsidian, Notion, Blender, SQLite) from the Dashboard and expose them through the same Gemini endpoint (`<server_id>__<tool>`).
- **Granular Security & Control**:
  - **Access Scope Modes**: `Full Access`, `Project Folders Only`, `Apps Only`, or `Project + Apps` (hot-reload).
  - **Per-Tool Policies**: `allow` / `ask` / `deny` (denied tools are dynamically hidden from `list_tools`).
  - **Live Approval Queue**: Tools set to `ask` pause and show an impact card in the Dashboard for 1-click Approve/Deny.
  - **Undo Stack + Diff Viewer**: Automatic snapshots before `write_file`/`edit_file`/`delete_path`/`move_path` with 1-click restore.
  - **Hardening**: Separate MCP & Admin tokens, constant-time verification, CSRF protection, optional TOTP 2FA, sliding-window rate limiter, command regex denylist, stdout secret redaction, and **Emergency Kill**.
  - **Per-OS protected paths**: the denylist is built for the host you are on (`C:\Windows\System32` on Windows, `/etc` + `/usr` + `/boot` on Linux, `/System` + `/Library` on macOS) and is ordinary editable configuration afterwards.
- **Offline-First Local Admin Dashboard (`http://127.0.0.1:8768`)**: Zero npm/CDN dependencies, **5-language switcher** (`English`, `Bahasa Indonesia`, `中文`, `日本語`, `Español`), configurable persistent login duration (`2h`–`30d`), SSE live status & audit log stream, CPU/RAM/Disk sparklines, autostart toggle, screenshot gallery, prompt library, persistent `memory.md` editor, and local scheduled tasks.

---

## Platform Support

| | Windows 10/11 | macOS 13+ | Linux (X11) |
|---|---|---|---|
| All 54 MCP tools | ✅ | ✅ | ✅ |
| Shell, files, Git, jobs, system info | ✅ | ✅ | ✅ |
| Screen capture | ✅ | ✅ with *Screen Recording* permission | ✅ X11 only |
| Mouse & keyboard control | ✅ | ✅ with *Accessibility* permission | ✅ X11 only |
| Window list / focus / close | ✅ | ✅ | ✅ X11 only |
| `inspect_ui` / `click_element` | ✅ UI Automation | `UNAVAILABLE` | `UNAVAILABLE` |
| Server identity | `WindowsPCAgent` | `MacPCAgent` | `LinuxPCAgent` |

`inspect_ui` and `click_element` read the Windows UI Automation tree, which has no equivalent on the other platforms; they return an `UNAVAILABLE:` line rather than a wrong answer. Everything else works everywhere.

---

## Quick Start — Windows 10/11

### Prerequisites
- **Windows 10/11** (interactive logged-in desktop session required for GUI tools)
- **Python 3.11 – 3.14**
- **Tailscale** (recommended — gives a free, permanent `https://<your-host>.ts.net` URL) or **cloudflared** (temporary URL)

### 1. Tailscale One-Time Setup (Recommended for Permanent URL)
If you want a permanent HTTPS URL that never changes across restarts:
1. **Install & Sign In**: Download Tailscale for Windows from https://tailscale.com/download/windows and sign in from the system tray icon.
2. **Enable MagicDNS & HTTPS Certificates**: Open the [Tailscale Admin Console → DNS](https://login.tailscale.com/admin/dns), ensure **MagicDNS** is **ON**, then scroll down and click **Enable HTTPS**.
3. **Enable Funnel (one-time)**: Run once in PowerShell:
   ```powershell
   tailscale funnel --bg 8767
   ```
   If Funnel is not enabled on your tailnet yet, Tailscale will print an approval link — open it in your browser and click **Enable Funnel**.
   > Want private tailnet-only access instead of public Funnel? Switch `tunnel.expose` to `"private"` in the Dashboard **Settings** tab (uses `tailscale serve`).

### 2. Download & Run Setup
```powershell
git clone https://github.com/AmajinXLab/gemini-pc-agent.git
cd gemini-pc-agent
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```
`setup.ps1` automatically creates an isolated `.venv` (pinning `mcp==1.30.0`), installs all dependencies, copies `config.example.json` → `config.json`, and generates `secret-token.txt` & `admin-token.txt` with user-only ACLs.

### 3. Start the Agent
```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Mode tailscale
```
Other modes:
```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Mode cloudflare  # temporary trycloudflare URL
powershell -ExecutionPolicy Bypass -File .\start.ps1 -Mode none        # local only (127.0.0.1:8767)
```
Your full MCP URL (`https://<your-host>.ts.net/<TOKEN>/mcp`) is saved to `public-url.txt` and copied to your clipboard automatically.

### 4. Open Local Admin Dashboard
Open **`http://127.0.0.1:8768`** in your browser and log in with the token in `admin-token.txt`.
From here you can toggle **Autostart (ON/OFF)**, set **Access Scope** (`Full` / `Project Folders` / `Apps Only` / `Project + Apps`), configure tool policies, approve `ask` requests, connect external MCP apps, and monitor live logs.

### 5. Connect to Gemini Web
1. Open `gemini.google.com` → **Settings** → **Connected Apps** → **Custom apps** → **Add a custom app**.
2. Paste your MCP URL: `https://<your-host>.ts.net/<TOKEN>/mcp`
3. Approve the connection — Gemini can now see and invoke your enabled PC tools.

---

## Quick Start — macOS

### Prerequisites
- **macOS 13 or newer**
- **Python 3.11 – 3.14** (`python3 --version`; install from python.org if it is older)
- **Xcode Command Line Tools** — `xcode-select --install` (needed to build a few wheels)

### 1. Install
```bash
git clone https://github.com/AmajinXLab/gemini-pc-agent.git
cd gemini-pc-agent

python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt -r requirements-macos.txt
```
`requirements.txt` holds the portable packages; `requirements-macos.txt` adds the PyObjC frameworks (`pyobjc-framework-Quartz`, `pyobjc-framework-ApplicationServices`) that the macOS GUI backend calls. Without them the server still boots and every non-GUI tool works — the GUI tools answer `UNAVAILABLE:` with the exact install line.

### 2. Generate the tokens
```bash
.venv/bin/python -c "import secrets,pathlib; pathlib.Path('secret-token.txt').write_text(secrets.token_urlsafe(32))"
.venv/bin/python -c "import secrets,pathlib; pathlib.Path('admin-token.txt').write_text(secrets.token_urlsafe(32))"
chmod 600 secret-token.txt admin-token.txt
cp config.example.json config.json
```
Never commit `secret-token.txt`, `admin-token.txt`, `admin-totp.txt`, or `config.json` — they are already in `.gitignore`.

### 3. Grant the two permissions
macOS will not let any process read the screen or synthesize input without explicit consent. Both are one-time, per-app, and cannot be granted from code:

1. **Screen Recording** — System Settings → Privacy & Security → **Screen Recording** → enable your terminal (or the Python binary running the agent). Restart the terminal afterwards.
2. **Accessibility** — System Settings → Privacy & Security → **Accessibility** → enable the same app.

Skipping these is not fatal: `take_screenshot` and the mouse/keyboard tools answer `UNAVAILABLE:` naming the exact Settings pane instead of pretending to work.

### 4. Start the agent
```bash
.venv/bin/python server.py
```
It listens on `127.0.0.1:8767` (MCP) and the dashboard binds `127.0.0.1:8768` separately. To expose it to Gemini Web:
```bash
tailscale funnel --bg 8767     # or: tailscale serve --bg 8767  (tailnet only)
```
Your MCP URL is `https://<your-host>.ts.net/<TOKEN>/mcp`, where `<TOKEN>` is the contents of `secret-token.txt`.

To run it in the background after you log out of the terminal:
```bash
nohup .venv/bin/python server.py > logs/server.out 2>&1 &
```
A LaunchAgent-based autostart is not installed by `setup.ps1` (that script is Windows-only); the `nohup` form above is the supported way to keep it running on macOS today.

---

## Quick Start — Linux

### Prerequisites
- Any current distribution (tested on Fedora)
- **Python 3.11 – 3.14** plus the venv module: `sudo dnf install python3-devel` or `sudo apt install python3-venv`
- **An X11 desktop session.** Wayland is detected and refused with a clear message — see [Wayland](#wayland) below.

### 1. System libraries
The agent drives X11 through `ctypes` against the libraries your desktop already ships, so there is nothing extra to install from PyPI:
- `libX11.so.6` — always present on an X11 desktop
- `libXtst.so.6` — synthetic input; `sudo dnf install libXtst` / `sudo apt install libxtst6`
- Optional, for fast non-ASCII typing: `xclip` or `xsel` (`sudo dnf install xclip`)

### 2. Install
```bash
git clone https://github.com/AmajinXLab/gemini-pc-agent.git
cd gemini-pc-agent

python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```
No `requirements-linux.txt` is needed: the Linux backend has no third-party dependencies.

### 3. Generate the tokens
```bash
.venv/bin/python -c "import secrets,pathlib; pathlib.Path('secret-token.txt').write_text(secrets.token_urlsafe(32))"
.venv/bin/python -c "import secrets,pathlib; pathlib.Path('admin-token.txt').write_text(secrets.token_urlsafe(32))"
chmod 600 secret-token.txt admin-token.txt
cp config.example.json config.json
```

### 4. Start the agent
```bash
.venv/bin/python server.py
```
Then expose it: `tailscale funnel --bg 8767` (public) or `tailscale serve --bg 8767` (tailnet only).

Because the desktop tools need your session, start the agent **from inside your graphical login** (a terminal window), not from a `systemd --user` unit that starts before the session — otherwise `DISPLAY` is unset and the GUI tools will correctly report that there is no desktop. `DISPLAY` and `XAUTHORITY` are read from the environment; nothing else is configured.

Background form:
```bash
nohup .venv/bin/python server.py > logs/server.out 2>&1 &
```

---

## Using it from Gemini Web

The steps are platform-independent once the server is up:

1. Open `gemini.google.com` → **Settings** → **Connected Apps** → **Custom apps** → **Add a custom app**.
2. Paste `https://<your-host>.ts.net/<TOKEN>/mcp`.
3. Approve the connection.

Gemini then sees whichever tools your policies allow. Two habits make it reliable:

- **Take a screenshot before and after every GUI action.** The tool descriptions already say this; it is what lets the model verify instead of assume.
- **Treat `UNAVAILABLE:` as the final answer.** It means the host genuinely cannot do that, and the line names the library, permission, or package to fix. Retrying it will never succeed.

Example, phrased the way Gemini handles it well:

> Take a screenshot, find the terminal window, click into it, and run `git status`.

On Linux that resolves to `take_screenshot` → `list_windows` → `mouse_click` → `type_text` → `press_key("enter")`, each of which returns a plain-text confirmation you can read back.

---

## Daily use

| Task | Windows | macOS / Linux |
|---|---|---|
| Start / restart | `.\start.ps1` | `.venv/bin/python server.py` |
| Health check | `.\start.ps1 -Status` | `curl -s 127.0.0.1:8767/health` |
| Stop | `.\start.ps1 -Stop` | `pkill -f "server.py"` |
| Rotate MCP token | `.\new-token.ps1 -Force` | regenerate `secret-token.txt` and restart |
| Rotate admin token | `.\new-token.ps1 -Admin -Force` | regenerate `admin-token.txt` and restart |
| Dashboard | `http://127.0.0.1:8768` | `http://127.0.0.1:8768` |

The dashboard **always** binds `127.0.0.1:8768` on every platform — it is never exposed through the tunnel and uses a token separate from the MCP endpoint.

---

## Verification

Windows (the historical scripts):
```powershell
.\.venv\Scripts\python.exe .\tests\test_auth.py https://<your-host>.ts.net (Get-Content .\secret-token.txt -Raw).Trim()
.\.venv\Scripts\python.exe .\tests\test_tools.py (Get-Content .\public-url.txt -Raw).Trim()
.\.venv\Scripts\python.exe .\tests\test_guardrails.py
.\.venv\Scripts\python.exe .\tests\test_phase3.py
.\.venv\Scripts\python.exe .\tests\test_phase4.py
.\.venv\Scripts\python.exe .\tests\test_phase5.py
.\.venv\Scripts\python.exe .\tests\test_phase6a.py
.\.venv\Scripts\python.exe .\tests\test_phase6b.py
```

macOS / Linux (pytest):
```bash
.venv/bin/python -m pytest tests/ -q
```

The three claims that matter most, checkable in a few seconds on any platform:
```bash
# 1. It boots headless — no display needed for the non-GUI surface
env -u DISPLAY .venv/bin/python -c "import server; server.build_app(); print('OK')"

# 2. All 54 tools are registered
env -u DISPLAY .venv/bin/python -c "import server; print(len(server.mcp._tool_manager.list_tools()))"

# 3. No Windows-only call leaked outside the platform seam (expect no output)
grep -rn 'import ctypes\|import pygetwindow\|import pyautogui\|startfile' server.py tools/ admin.py watchdog.py
```

To exercise the GUI tests without a physical screen, run them under a virtual X server:
```bash
Xvfb :99 -screen 0 1280x800x24 -noreset &
DISPLAY=:99 .venv/bin/python -m pytest tests/ -q
```
The `-noreset` flag matters: without it Xvfb resets the pointer to the centre whenever the last client disconnects, which makes pointer assertions look broken when they are not.

---

## When a tool answers `UNAVAILABLE:`

Every capability that cannot run on this host returns one line starting with `UNAVAILABLE:` and ending with the fix. The message is the documentation:

| Message mentions | Meaning |
|---|---|
| `libXtst` | Install it: `sudo dnf install libXtst` / `sudo apt install libxtst6` |
| `Wayland session` | You are on Wayland; use an X11 session or a virtual X server |
| `Screen Recording` (macOS) | Grant it in System Settings → Privacy & Security |
| `Accessibility` (macOS) | Grant it in System Settings → Privacy & Security |
| `PyObjC Quartz` (macOS) | `pip install -r requirements-macos.txt` |
| `not implemented` | A Windows-only feature (`inspect_ui`, `click_element`) |

### Wayland
Wayland deliberately hides screen contents and blocks synthetic input from unprivileged processes. The agent refuses with an explicit message instead of capturing black frames:

```
UNAVAILABLE: This is a Wayland session: no X11 display is available for screen capture or input.
```

Options, best first: log into an X11 session from your display manager; or enable Xwayland and set `DISPLAY`; or run headless under `Xvfb` for testing. The non-GUI tools (shell, files, Git, jobs, system info) work on Wayland without any of this.

---

## Ports and environment

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_AGENT_PORT` | `8767` | MCP listen port |
| `GEMINI_AGENT_HOST` | `127.0.0.1` | MCP bind address |
| `AGENT_PLATFORM` | auto | Force a backend: `windows`, `macos`, `linux` (tests and probes) |
| `DISPLAY` | — | X11 display, Linux only |

The admin dashboard port is fixed at `8768` and always binds loopback.

`python server.py 9000 0.0.0.0` overrides port and host positionally. Binding `0.0.0.0` puts an authenticated endpoint on every interface — for LAN testing only; production exposes it through Tailscale instead.

---

## Architecture

Platform differences live in one place: `agent_platform/`. Tools never import an OS library; they call a backend method and render the result.

```
agent_platform/
  base.py      Protocol every backend satisfies + Unavailable result type
  windows.py   PowerShell/cmd, pywin32 window control, UI Automation
  macos.py     Quartz/CoreGraphics via PyObjC
  linux.py     X11 capabilities + POSIX shell behaviour
  _posix.py    Shared POSIX behaviour (sh/bash/zsh, psutil, signals)
  _x11.py      Raw X11 via ctypes (libX11 + libXtst) — no pip dependency
```

Two rules keep it honest:

- **`agent_platform.current()` picks the backend** from `AGENT_PLATFORM` or `sys.platform`. Nothing else branches on the OS.
- **Windows-only constants never leave `windows.py`.** `tests/test_t5_posix_surface.py` scans the tree and fails the build if `CREATE_NO_WINDOW`, `taskkill`, or `os.startfile` appears in `server.py`, `tools/`, `admin.py`, or `watchdog.py`.

---

## Security Notice

Read [SECURITY.md](SECURITY.md) before exposing your endpoint. Never commit `secret-token.txt`, `admin-token.txt`, `admin-totp.txt`, `public-url.txt`, or `config.json`.

## License

MIT — see [LICENSE](LICENSE).
