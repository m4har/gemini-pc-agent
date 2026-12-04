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
See [Connecting Gemini Web to this agent](#connecting-gemini-web-to-this-agent) below for the full walkthrough, the dashboard shortcut and the troubleshooting table.

---

## Quick Start — macOS

### Prerequisites
- **macOS 13 or newer**
- **Python 3.10 or newer** (`python3 --version`, or `brew install python@3.12`)
- **Xcode Command Line Tools** — `xcode-select --install` (a few wheels need a compiler)

### 1. Run setup
```bash
git clone https://github.com/m4har/gemini-pc-agent.git
cd gemini-pc-agent
./setup.sh
```
`setup.sh` creates `.venv`, installs `requirements.txt` plus `requirements-macos.txt`, writes `config.json` and both token files if they are missing, then verifies that `mcp` imports and is still the 1.x line. It never deletes an existing venv or overwrites an existing `config.json`; use `./setup.sh --reinstall` to rebuild the venv from scratch.

`requirements-macos.txt` adds the PyObjC frameworks (`pyobjc-framework-Quartz`, `pyobjc-framework-ApplicationServices`) the GUI backend calls. If pip could not install them the server still boots and every non-GUI tool works — the GUI tools answer `UNAVAILABLE:` naming the install line.

### 2. Grant the two permissions
macOS will not let any process read the screen or synthesize input without explicit consent. Both are one-time, per-app, and cannot be granted from code:

1. **Screen Recording** — System Settings → Privacy & Security → **Screen Recording** → enable your terminal (or the Python binary running the agent). Restart the terminal afterwards.
2. **Accessibility** — System Settings → Privacy & Security → **Accessibility** → enable the same app.

Skipping these is not fatal: `take_screenshot` and the mouse/keyboard tools answer `UNAVAILABLE:` naming the exact Settings pane instead of pretending to work. The dashboard shows them as `needs-grant` rather than `unsupported`, because a grant is all that is missing.

### 3. Start the agent
```bash
./start.sh                # mode from config.json
./start.sh --mode cloudflare
./start.sh --port 8790
```
`start.sh` is the POSIX counterpart of `start.ps1` and behaves the same way: `config.json` is the single source of truth, explicit flags win, it refuses to start a second instance, it writes `logs/runtime.json` for the watchdog, and it records `logs/state.json` with the real PIDs.

Output:
```
===SUMMARY===
Mode: tailscale
Watchdog: running  PID=4711
MCP_Server: running  PID=4713  port=8767
Admin_UI: running  PID=4714  http://0.0.0.0:8768 (reachable on this host's interfaces)
PublicURL: https://<your-host>.ts.net
MCP_Endpoint: https://<your-host>.ts.net/<TOKEN>/mcp
=============
```

The URL is also copied to the clipboard (via `pbcopy`) and written to `public-url.txt`.

### 4. Autostart
```bash
./start.sh --status       # shows Autostart: ON / OFF
```
Toggle it in the dashboard's **Settings** tab, or write the LaunchAgent directly:
```bash
.venv/bin/python -c "import agent_platform; print(agent_platform.current().set_autostart(True))"
```
That writes `~/Library/LaunchAgents/com.geminipcagent.agent.plist` pointing at `start.sh`. Disable with `set_autostart(False)`; the file is removed, nothing else is touched.

### 5. Run from any directory
Every script resolves its own path, so `~/gemini-pc-agent/start.sh` works from any cwd, and so does a symlink.

---

## Quick Start — Linux

### Prerequisites
- Any current distribution (developed and tested on Fedora 44)
- **Python 3.10 or newer** plus the venv module: `sudo dnf install python3-devel` or `sudo apt install python3-venv`
- **An X11 desktop session.** Wayland is detected and refused with a clear message — see [Wayland](#wayland) below.

### 1. System libraries
The agent drives X11 through `ctypes` against the libraries your desktop already ships, so nothing extra comes from PyPI:
- `libX11.so.6` — always present on an X11 desktop
- `libXtst.so.6` — synthetic input; `sudo dnf install libXtst` / `sudo apt install libxtst6`
- Optional, for a clipboard that survives the agent: `xclip` or `xsel` (`sudo dnf install xclip`). Without it the agent falls back to Tk and its own `_clipowner` daemon, which keeps the selection alive while the agent runs.

### 2. Run setup
```bash
git clone https://github.com/m4har/gemini-pc-agent.git
cd gemini-pc-agent
./setup.sh
```
There is no `requirements-linux.txt`: the Linux backend has no third-party dependencies beyond `requirements.txt`. `setup.sh` reports the optional tools it could not find (`notify-send`, `systemd-inhibit`, `wpctl`, `xclip`) and keeps going — those capabilities show up as `needs-package` in the dashboard, with the package name in the remediation column.

### 3. Start the agent
```bash
./start.sh
./start.sh --mode tailscale    # public, permanent URL
./start.sh --mode cloudflare   # temporary quick tunnel
./start.sh --mode none         # local only
```

Start it **from inside your graphical login** (a terminal in the session), not from a `systemd --user` unit that runs before the session exists — otherwise `DISPLAY` is unset and the GUI tools correctly report that there is no desktop. `DISPLAY` and `XAUTHORITY` are read from the environment; nothing else needs configuring.

### 4. Autostart
```bash
.venv/bin/python -c "import agent_platform; print(agent_platform.current().set_autostart(True))"
```
That writes `~/.config/autostart/gemini-pc-agent.desktop` (honouring `XDG_CONFIG_HOME`) with an `Exec=` pointing at `start.sh`. A `systemd --user` unit is deliberately *not* used: it would start outside the graphical session and lose the display. Remove with `set_autostart(False)`.

---

## Web configuration

Everything the agent does is configurable from the dashboard at `http://127.0.0.1:8768` — no file editing needed. The dashboard uses `admin-token.txt`, separate from the MCP token. It binds `127.0.0.1` by default; set **Admin Dashboard → Bind Host** to `0.0.0.0` (or a single interface address such as your Tailscale IP) to reach it from another machine. It is never proxied through the tunnel, so widening it only reaches the host's own interfaces.

### Settings tab

Four cards, all writing through `/api/config`:

- **Server** — MCP host and port, the public base URL, and the policy default.
- **Tunnel** — `tailscale` / `cloudflare` / `none`, `expose: public | private` (funnel vs. tailnet-only), and `https_port` (default `443`).
- **Admin Dashboard** — enable it, set its port, toggle TOTP. The form refuses `admin.port == server.port` and says so; this is the one setting the backend will not accept.
- **Logging & Default Policy** — audit retention and whether new tools start allowed or denied.

Changes are validated before they are written, and `POST /api/config/reset` restores the defaults. Nothing restarts automatically: the dashboard tells you the change is saved, and the **Runtime & Service** card has the restart button.

### When something else already owns port 443

Tailscale Funnel and Serve terminate TLS on port 443 by default. If the machine already serves HTTPS there (Caddy, nginx, another reverse proxy), Tailscale cannot bind it and the public URL answers with that other service instead of the agent. Set **Tunnel → Public HTTPS Port** to `8443` in the dashboard, save, and restart. Tailscale will print the new URL as `https://<host>.<tailnet>.ts.net:8443`, and `start.sh` picks the port up from `config.json` on every start (it also tears down a stale handler on 443 so a previous run cannot linger).

Verify with:

```bash
curl -s https://<host>.<tailnet>.ts.net:8443/health
# {"status":"ok","server":"LinuxPCAgent", ..., "auth":"bearer-token","tools":54,...}
```

The MCP client URL becomes `https://<host>.<tailnet>.ts.net:8443/<token>/mcp`; `start.sh` prints it in its summary as `MCP_Endpoint`.

### Connect Gemini tab

The **Connect Gemini** tab is the setup page for the connector, and it is the fastest way to get the right URL without reading a token file:

- **Public MCP URL** is the value to paste into `gemini.google.com`: the tunnel host plus the access token path, ending in `/mcp`.
- **Local MCP URL** is `http://127.0.0.1:<mcp port>/mcp`, for a client on this machine.
- **Copy Public MCP URL** and **Copy Local URL** put either value on the clipboard. Clipboard access can be blocked when the dashboard is opened over plain http on a LAN or tailnet address; if the copy fails, select the field and press Ctrl+C.
- **Public tunnel** and **Local server** are live probes run when the tab loads: green means the request succeeded, red means it did not. Public tunnel also reports how many tools the other side sees.
- **Refresh** re-runs both probes and re-reads the URL, for example after `./start.sh`.

Nothing on this tab is stored: the values come from `/api/status`, which reads `public-url.txt` and the running configuration.

### Platform & Capabilities card

![The Platform & Capabilities and Runtime & Service cards, filled in on a Linux host](docs/dashboard-platform-capabilities.png)

This is the honest inventory of the current host, served by `GET /api/platform`:

```json
{
  "platform": {
    "name": "linux", "label": "linux", "family": "linux",
    "python": "3.14.9", "venv": "/path/.venv/bin/python",
    "server_port": 8767, "admin_port": 8768,
    "pid": 4714, "uptime": 812,
    "autostart_enabled": false, "launcher": "start.sh"
  },
  "capabilities": [
    {"name": "screen.capture", "state": "available",
     "reason": "X11 display reachable.", "remediation": null},
    {"name": "clipboard.image", "state": "needs-package",
     "reason": "Reading an image off the clipboard needs an image-aware tool.",
     "remediation": "Use take_screenshot and read the file instead."}
  ],
  "summary": {"available": 21, "needs-grant": 0, "needs-package": 1, "unsupported": 1}
}
```

Every row carries one of four states:

| State | Means | What to do |
|---|---|---|
| `available` | Works right now | Nothing |
| `needs-grant` | The OS permission is not granted (macOS Screen Recording / Accessibility) | Grant it in System Settings, restart the agent |
| `needs-package` | A binary or Python package is missing | The remediation column names the package or the command |
| `unsupported` | This host genuinely cannot do it (no battery, Wayland, no WM) | Nothing installs it; the reason says why |

The same report is on the command line:
```bash
./status.sh
```

### Runtime & Service card

Start, stop and restart the agent from the browser. The buttons call `POST /api/service/<action>`, which runs `start.ps1` on Windows and `start.sh` on macOS and Linux — the same scripts you would type, detached so the HTTP response arrives before the process tree goes away.

The card also shows platform, Python, venv path, both ports, PID, uptime, autostart state, and the active launcher, and carries the autostart toggle.

### What the dashboard will not do

It will not let you set `admin.port` equal to `server.port`, enable the dashboard on a non-loopback interface, or claim a capability the backend reported as unavailable. Those refusals are the design: **Never Public by Accident.**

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

## Connecting Gemini Web to this agent

Gemini Web connects to this agent as a **custom MCP app**. Nothing is installed on the Gemini side, no Google credential is ever handed to the agent, and the account relationship stays entirely inside your browser session. The agent only sees MCP requests that arrive over HTTPS at its own URL.

### 1. Get the endpoint from the dashboard

Open the dashboard, sign in, and click **Connect Gemini** in the left rail. The tab shows two things:

- **Public MCP URL** — `https://<host>.<tailnet>.ts.net/<TOKEN>/mcp`, the value to paste into Gemini.
- **Local MCP URL** — `http://127.0.0.1:8767/mcp`, for a client running on this same machine.

**Copy Public MCP URL** puts the first one on the clipboard. The same value is written to `public-url.txt` and printed as `MCP_Endpoint` when the agent starts:

```
MCP_Endpoint: https://<host>.<tailnet>.ts.net/<TOKEN>/mcp
```

From a shell, without the dashboard:

```bash
cat public-url.txt
```

### 2. Check the tunnel is actually up before you paste

The status fields on the same card are live probes, not stored state:

| Field | Meaning |
| --- | --- |
| **Public tunnel** | Result of an HTTPS request to `<public>/health` from the agent itself. `ok (54 tools)` is what you want. |
| **Local server** | Result of a request to `http://127.0.0.1:8767/health`. If this is down, the process is not running. |

Or from a shell:

```bash
curl -s https://<host>.<tailnet>.ts.net/health
# {"status":"ok","server":"LinuxPCAgent","auth":"bearer-token","tools":54,...}
```

A `000`, `502` or connection error means the tunnel is not delivering: check `tailscale funnel status`, confirm nothing else owns port 443, then restart with `./start.sh`.

### 3. Add the custom app in Gemini

1. Open `gemini.google.com` and sign in with the Google account you want to use. The agent never sees which account it is; the URL is the only thing it checks.
2. **Settings** → **Connected Apps** → **Custom apps** → **Add a custom app**.
3. Paste the **Public MCP URL** and save.
4. Approve the connection when Gemini asks. Gemini will then call `initialize` and `tools/list`, and the tools appear in its tool picker.

If the **Custom apps** entry is missing from your account's Settings, the connector is not enabled for that account or workspace by Google. It is not something this project can toggle.

### 4. Prove it works

Ask Gemini for something harmless and observable:

> Use `get_system_info` and tell me the OS, CPU count and free memory.

Then check the reply and, on the dashboard, **Audit Log**. A successful call is written there with the tool name and a timestamp. If the reply arrives but the audit log stays empty, Gemini is answering from the model rather than calling the tool.

### 5. Troubleshooting

| Symptom in Gemini | Cause | Fix |
| --- | --- | --- |
| "Could not reach the app" / connection failed | Tunnel off, wrong port, or 443 owned by another proxy | `tailscale funnel status`, `ss -tln \| grep ':443'`, then `./start.sh` |
| 401 / unauthorized | URL pasted without the `/<TOKEN>/` segment | Copy the whole value from the **Connect Gemini** tab |
| Connects, but no tools listed | Every tool set to `deny`, or Access Scope excludes them | **Settings → Access Scope**, **Tools** tab policies |
| Tool call returns `ask` / pending | That tool's policy is `ask` | Approve it in **Approvals**, or set the tool to `allow` |
| Works locally, fails from Gemini | App is on loopback and the tunnel is not registered | `tailscale funnel --bg <port>` |

### 6. Treat the URL as a credential

The path segment is the access token. Anyone holding the full URL can run commands on this machine, so:

- Do not paste it into issues, screenshots, chat or a shared document.
- Rotate it after testing: `./stop.sh && rm secret-token.txt && ./setup.sh && ./start.sh` writes a new token and a new URL. The old URL stops working immediately.
- Before connecting a work or shared account, narrow **Access Scope** in the Security tab and set the tools you do not want to `deny`.
- Turn the tunnel off when you are done: `./stop.sh` tears down the Funnel handler with the process.

---

## Daily use

| Task | Windows | macOS / Linux |
|---|---|---|
| Setup | `.\setup.ps1` | `./setup.sh` |
| Start / restart | `.\start.ps1` | `./start.sh` |
| Health check | `.\start.ps1 -Status` | `./status.sh` |
| Stop | `.\start.ps1 -Stop` | `./stop.sh` |
| Rotate MCP token | `.\new-token.ps1 -Force` | regenerate `secret-token.txt` and restart |
| Rotate admin token | `.\new-token.ps1 -Admin -Force` | regenerate `admin-token.txt` and restart |
| Dashboard | `http://127.0.0.1:8768` | `http://127.0.0.1:8768` |

The dashboard binds `127.0.0.1:8768` by default and is never proxied through the tunnel. `admin.host` accepts a literal IPv4 address or `localhost`; the default is loopback, and widening it is an explicit choice. It always uses a token separate from the MCP endpoint.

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

The POSIX scripts, end to end — this is the check that matters for macOS and Linux:
```bash
./setup.sh                 # venv, deps, config, tokens, mcp version
./start.sh --port 8797     # starts, refuses a second instance
./status.sh                # health, PIDs, ports, capability summary
curl -s 127.0.0.1:8797/health
./stop.sh                  # no processes left afterwards
pgrep -fa "gemini-pc-agent/(server|admin|watchdog).py" || echo "clean"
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

The admin dashboard port is fixed at `8768`. `admin.host` defaults to loopback; set it to `0.0.0.0` or a literal interface address to reach the dashboard from another machine on the same LAN or tailnet.

`start.sh` and `start.ps1` both write `logs/runtime.json` (what the watchdog reads — a detached child may not inherit the environment) and `logs/state.json` (`started_at`, `watchdog_pid`, `server_pid`, `admin_pid`, `tunnel_pid`, ports, mode, url). `status.sh` and the dashboard's Runtime card read the same files.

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
  _posix.py    Shared POSIX behaviour (sh/bash/zsh, psutil, signals, clipboard,
               volume, lock, autostart, notifications)
  _x11.py      Raw X11 via ctypes (libX11 + libXtst) — no pip dependency
  _clipowner.py  Clipboard-owning daemon, so a selection survives its setter
  caps.py      Capability catalogue, state vocabulary and the report aggregator
```

Scripts, one per OS family, same behaviour:

```
start.ps1 / setup.ps1 / new-token.ps1   Windows
start.sh  / setup.sh  / stop.sh / status.sh   macOS + Linux
```

Two rules keep it honest:

- **`agent_platform.current()` picks the backend** from `AGENT_PLATFORM` or `sys.platform`. Nothing else branches on the OS.
- **Windows-only constants never leave `windows.py`.** `tests/test_t5_posix_surface.py` scans the tree and fails the build if `CREATE_NO_WINDOW`, `taskkill`, or `os.startfile` appears in `server.py`, `tools/`, `admin.py`, or `watchdog.py`.

---

## Security Notice

Read [SECURITY.md](SECURITY.md) before exposing your endpoint. Never commit `secret-token.txt`, `admin-token.txt`, `admin-totp.txt`, `public-url.txt`, or `config.json`.

## License

MIT — see [LICENSE](LICENSE).
