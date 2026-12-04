# =============================================================================
#  Gemini PC Agent - start / stop / status
#
#  Usage:
#     powershell -ExecutionPolicy Bypass -File start.ps1
#     powershell -ExecutionPolicy Bypass -File start.ps1 -Stop
#     powershell -ExecutionPolicy Bypass -File start.ps1 -Status
#     powershell -ExecutionPolicy Bypass -File start.ps1 -Mode tailscale
#     powershell -ExecutionPolicy Bypass -File start.ps1 -Mode cloudflare
#     powershell -ExecutionPolicy Bypass -File start.ps1 -Port 8790
#
#  Modes:
#     tailscale  (default) - permanent URL via Tailscale Funnel
#                          https://<host>.<tailnet>.ts.net  (never changes)
#     cloudflare           - temporary URL via Cloudflare Quick Tunnel
#                          https://<random>.trycloudflare.com  (changes each run)
#
#  The public URL is written to public-url.txt and copied to the clipboard.
# =============================================================================

param(
    [switch]$Stop,
    [switch]$Status,
    [ValidateSet("tailscale", "cloudflare", "none")]
    [string]$Mode = "tailscale",
    [int]$Port = 8767
)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Logs = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $Logs | Out-Null

$StateFile = Join-Path $Logs "state.json"
$Heartbeat = Join-Path $Logs "heartbeat.json"
$UrlFile = Join-Path $Root "public-url.txt"
$TokenFile = Join-Path $Root "secret-token.txt"
$AdminTokenFile = Join-Path $Root "admin-token.txt"
$ConfigFile = Join-Path $Root "config.json"

# Load config.json as single source of truth; explicit CLI params override it.
$AdminEnabled = $true
$AdminPort = 8768
$Expose = "public"
if (Test-Path $ConfigFile) {
    try {
        $cfgJson = Get-Content $ConfigFile -Raw | ConvertFrom-Json
        if (-not $PSBoundParameters.ContainsKey("Port") -and $cfgJson.server.port) {
            $Port = [int]$cfgJson.server.port
        }
        if (-not $PSBoundParameters.ContainsKey("Mode") -and $cfgJson.tunnel.mode) {
            $Mode = [string]$cfgJson.tunnel.mode
        }
        if ($cfgJson.tunnel.expose -in @("public", "private")) {
            $Expose = [string]$cfgJson.tunnel.expose
        }
        if ($null -ne $cfgJson.admin.enabled) {
            $AdminEnabled = [bool]$cfgJson.admin.enabled
        }
        if ($cfgJson.admin.port) {
            $AdminPort = [int]$cfgJson.admin.port
        }
    } catch { }
}

if ($AdminEnabled -and ($AdminPort -eq $Port)) {
    Write-Error "SECURITY REFUSAL: admin.port ($AdminPort) must NOT equal MCP/tunnel port ($Port)."
    exit 1
}

$PythonExe = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    # Fall back to the system Python when the venv has not been created yet.
    $PythonExe = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $PythonExe) { $PythonExe = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe" }
}
# pythonw.exe has NO console attached. The watchdog must not share a console
# with the cmd.exe wrapper, otherwise a console control event (CTRL_C sent
# when the wrapper is torn down) kills the watchdog and leaves the agent
# running unsupervised.
$PythonwExe = Join-Path (Split-Path -Parent $PythonExe) "pythonw.exe"
if (-not (Test-Path $PythonwExe)) { $PythonwExe = $PythonExe }
$TailscaleExe = "C:\Program Files\Tailscale\tailscale.exe"
$CloudflaredExe = "C:\Program Files (x86)\cloudflared\cloudflared.exe"


function Get-PublicUrl {
    <# Returns the base HTTPS URL (no /mcp suffix) for the current mode/expose. #>
    if ($Mode -eq "tailscale" -and (Test-Path $TailscaleExe)) {
        try {
            $subcmd = if ($Expose -eq "private") { "serve" } else { "funnel" }
            $raw = & $TailscaleExe $subcmd status --json 2>$null
            if ($raw) {
                $json = (($raw -join "`n") | ConvertFrom-Json)
                $hostKey = $json.AllowFunnel.PSObject.Properties | Select-Object -First 1
                if (-not $hostKey -and $json.Web) {
                    $hostKey = $json.Web.PSObject.Properties | Select-Object -First 1
                }
                if ($hostKey) {
                    $hostname = $hostKey.Name -replace ':443$', ''
                    if ($hostname) { return "https://$hostname" }
                }
            }
        } catch { }
    }
    # Only fall back to public-url.txt for the cloudflare mode; in tailscale mode
    # a stale file would point at an old, dead quick-tunnel URL.
    if ($Mode -eq "cloudflare" -and (Test-Path $UrlFile)) {
        $raw = (Get-Content $UrlFile -Raw).Trim()
        if ($raw) { return ($raw -replace '/mcp$', '') }
    }
    return $null
}


function Stop-Agent {
    Write-Output "Stopping Gemini PC Agent..."
    if (Test-Path $StateFile) {
        $state = Get-Content $StateFile -Raw | ConvertFrom-Json
        foreach ($procId in @($state.watchdog_pid, $state.server_pid, $state.admin_pid, $state.tunnel_pid)) {
            if ($procId) {
                Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue
                Write-Output "  killed PID $procId"
            }
        }
        Remove-Item $StateFile -Force -ErrorAction SilentlyContinue
    }

    # leftovers by port / command line (survive a lost state file)
    foreach ($p in @($Port, $AdminPort)) {
        Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue |
            ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
    }
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*Gemini-PC-Agent*server.py*' -or $_.CommandLine -like '*Gemini-PC-Agent*watchdog.py*' -or $_.CommandLine -like '*Gemini-PC-Agent*admin.py*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

    if ($Mode -eq "tailscale" -and (Test-Path $TailscaleExe)) {
        & $TailscaleExe funnel --https=443 off 2>&1 | Out-Null
        & $TailscaleExe serve --https=443 off 2>&1 | Out-Null
        Write-Output "  tailscale funnel/serve off"
    }

    Remove-Item $Heartbeat -Force -ErrorAction SilentlyContinue
    Write-Output "Stopped."
    exit 0
}


if ($Stop) { Stop-Agent }

# -----------------------------------------------------------------------------
#  STATUS mode
# -----------------------------------------------------------------------------
if ($Status) {
    Write-Output "===SUMMARY==="

    $beat = $null
    if (Test-Path $Heartbeat) {
        try { $beat = Get-Content $Heartbeat -Raw | ConvertFrom-Json } catch { }
    }

    # A heartbeat file is NOT proof of life: it survives a crash. Only trust
    # it when it is fresh (the watchdog beats every 30 s).
    $HeartbeatMaxAge = 90
    $watchdogAlive = $false
    if ($beat -and $beat.alive) {
        $age = (Get-Date) - [datetime]$beat.timestamp
        $ageSec = [int]$age.TotalSeconds
        if ($ageSec -le $HeartbeatMaxAge) {
            $watchdogAlive = $true
            Write-Output "Watchdog: ALIVE (last beat $($beat.timestamp), ${ageSec}s ago)"
            Write-Output "Mode: $($beat.mode)  Port: $($beat.port)"
        } else {
            Write-Output "Watchdog: DEAD (heartbeat stale: $($beat.timestamp), ${ageSec}s ago)"
            Write-Output "  -> agent is running unsupervised; run start.ps1 to recover"
        }
    } else {
        Write-Output "Watchdog: STOPPED"
    }

    if (Test-Path $StateFile) {
        $st = Get-Content $StateFile -Raw | ConvertFrom-Json
        $sp = Get-Process -Id $st.watchdog_pid -ErrorAction SilentlyContinue
        if ($sp) { Write-Output "WatchdogPID: $($sp.Id) (running)" }
        else { Write-Output "WatchdogPID: not running" }
    }

    # The server can outlive the watchdog, so report that state explicitly.
    if (-not $watchdogAlive) {
        $srvProc = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -like "*Gemini-PC-Agent*server.py*" } |
            Select-Object -First 1
        if ($srvProc) {
            Write-Output "MCPServer: running (UNSUPERVISED) PID=$($srvProc.ProcessId)"
        }
    }

    try {
        $local = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 5
        Write-Output "LocalHealth: OK (tools=$($local.tools), auth=$($local.auth))"
    } catch {
        Write-Output "LocalHealth: FAILED"
    }

    if ($AdminEnabled) {
        try {
            $adm = Invoke-RestMethod -Uri "http://127.0.0.1:$AdminPort/health" -TimeoutSec 5
            Write-Output "AdminHealth: OK (http://127.0.0.1:$AdminPort, auth=$($adm.auth))"
        } catch {
            Write-Output "AdminHealth: FAILED (http://127.0.0.1:$AdminPort)"
        }
    }

    $pub = Get-PublicUrl
    if ($pub) {
        Write-Output "PublicURL: $pub"
        $pubOk = $false
        for ($i = 0; $i -lt 3; $i++) {
            try {
                $ph = Invoke-RestMethod -Uri "$pub/health" -TimeoutSec 25
                Write-Output "PublicHealth: OK (tools=$($ph.tools))"
                $pubOk = $true
                break
            } catch {
                Start-Sleep -Seconds 3
            }
        }
        if (-not $pubOk) { Write-Output "PublicHealth: FAILED" }
    } else {
        Write-Output "PublicURL: (none)"
    }

    if (Test-Path $TokenFile) {
        Write-Output "Auth: token required (secret-token.txt present)"
    } else {
        Write-Output "Auth: NONE (open endpoint)"
    }
    Write-Output "============="
    exit 0
}


# -----------------------------------------------------------------------------
#  START mode
# -----------------------------------------------------------------------------

# stop any previous instance first
if (Test-Path $StateFile) {
    $old = Get-Content $StateFile -Raw | ConvertFrom-Json
    foreach ($procId in @($old.watchdog_pid, $old.server_pid, $old.admin_pid, $old.tunnel_pid)) {
        if ($procId) { Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue }
    }
    Remove-Item $StateFile -Force -ErrorAction SilentlyContinue
}
foreach ($p in @($Port, $AdminPort)) {
    Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue |
        ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
}
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like '*Gemini-PC-Agent*server.py*' -or $_.CommandLine -like '*Gemini-PC-Agent*watchdog.py*' -or $_.CommandLine -like '*Gemini-PC-Agent*admin.py*' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 1

# Ensure admin-token.txt exists when admin dashboard is enabled
if ($AdminEnabled -and (-not (Test-Path $AdminTokenFile))) {
    & (Join-Path $Root "new-token.ps1") -Admin | Out-Null
}

# --- token -------------------------------------------------------------------
# If secret-token.txt exists, the server requires it. Otherwise the endpoint is open.
$env:GEMINI_AGENT_TOKEN = ""
if (Test-Path $TokenFile) {
    $tok = (Get-Content $TokenFile -Raw).Trim()
    if ($tok) { $env:GEMINI_AGENT_TOKEN = $tok }
}

# --- tunnel mode -------------------------------------------------------------
$publicUrl = $null

if ($Mode -eq "tailscale") {
    if (-not (Test-Path $TailscaleExe)) {
        Write-Error "Tailscale not found at $TailscaleExe. Install it or use -Mode cloudflare."
        exit 1
    }
    # Tailscale must be logged in
    $tsState = (& $TailscaleExe status --json 2>$null | ConvertFrom-Json).BackendState
    if ($tsState -ne "Running") {
        Write-Output "Tailscale backend is '$tsState' - starting it..."
        & $TailscaleExe up 2>&1 | Out-Null
        Start-Sleep -Seconds 4
    }
    # F-502: Support both public (tailscale funnel) and private (tailscale serve, tailnet-only).
    if ($Expose -eq "private") {
        & $TailscaleExe funnel --https=443 off 2>&1 | Out-Null
        & $TailscaleExe serve --bg $Port 2>&1 | Out-Null
    } else {
        & $TailscaleExe funnel --bg $Port 2>&1 | Out-Null
    }
    Start-Sleep -Seconds 3
    $publicUrl = Get-PublicUrl
    if (-not $publicUrl) {
        Write-Error "Could not determine the Tailscale ($Expose) URL."
        & $TailscaleExe $(if ($Expose -eq "private") { "serve" } else { "funnel" }) status 2>&1 | Write-Output
        exit 1
    }
}
elseif ($Mode -eq "cloudflare") {
    if (-not (Test-Path $CloudflaredExe)) {
        Write-Error "cloudflared not found at $CloudflaredExe"
        exit 1
    }
    # Quick tunnel: the watchdog keeps it alive; the URL is read from its log.
    $publicUrl = $null
}

# --- preflight: the venv pins a known-good `mcp` version -------------------
# A system-wide pip upgrade once broke this agent (mcp 2.x renamed FastMCP).
# The project venv isolates us from that, but verify it before starting.
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $VenvPython) {
    try {
        $mcpVer = (& $VenvPython -c "import importlib.metadata as m; print(m.version('mcp'))" 2>$null | Select-Object -Last 1)
        if ($mcpVer) {
            $major = [int]($mcpVer -split '\.')[0]
            if ($major -ge 2) {
                Write-Error "The project venv has mcp $mcpVer, but this server needs mcp 1.x (FastMCP). Fix with:"
                Write-Error "  .\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-windows.txt --force-reinstall"
                exit 1
            }
        }
    } catch {
        Write-Warning "Could not verify the mcp version in the venv."
    }
} else {
    Write-Warning "No project venv found at .venv - falling back to the system Python."
    Write-Warning "Create it to avoid dependency drift:"
    Write-Warning "  python -m venv .venv"
    Write-Warning "  .\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-windows.txt"
}

# --- watchdog ----------------------------------------------------------------
# Spawned via WMI so it is NOT tied to this script's job object and survives
# the shell closing. It keeps the MCP server + tunnel alive and restarts them.
function Start-Detached {
    param([string]$CommandLine, [string]$WorkingDirectory)
    $cmd = "cmd.exe /c `"pushd `"$WorkingDirectory`" && $CommandLine`""
    $result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd }
    if ($result.ReturnValue -ne 0) { throw "WMI process creation failed (code $($result.ReturnValue))" }
    return $result.ProcessId
}

$watchdogOut = Join-Path $Logs "watchdog.out.log"
$watchdogErr = Join-Path $Logs "watchdog.err.log"

# Write the runtime config BEFORE spawning the watchdog.
# The watchdog reads this file at startup, and WMI-spawned processes do not
# inherit environment variables - so this file is the only way it learns the
# mode, the port and the token.
# `port` is the local MCP port; `target` is what the tunnel forwards to.
@{
    mode          = $Mode
    expose        = $Expose
    target        = $Port
    port          = $Port
    token         = $env:GEMINI_AGENT_TOKEN
    admin_enabled = $AdminEnabled
    admin_port    = $AdminPort
} | ConvertTo-Json | Set-Content -Path (Join-Path $Logs "runtime.json") -Encoding UTF8

$watchdogCmd = "`"$PythonwExe`" `"$Root\watchdog.py`" >> `"$watchdogOut`" 2>> `"$watchdogErr`""
$watchdogPid = Start-Detached -CommandLine $watchdogCmd -WorkingDirectory $Root

# --- wait for the server -----------------------------------------------------
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Milliseconds 500
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { $ready = $true; break }
}
if (-not $ready) {
    Write-Error "MCP server failed to start on port $Port."
    Get-Content (Join-Path $Logs "watchdog.err.log") -Tail 20 -ErrorAction SilentlyContinue
    exit 1
}

# --- resolve real PIDs -------------------------------------------------------
# WMI returns the PID of the cmd.exe wrapper, so resolve the real python PIDs
# by matching the command line (newest first).
$serverPid = (Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*Gemini-PC-Agent*server.py*" } |
    Sort-Object CreationDate -Descending | Select-Object -First 1).ProcessId

$adminPid = $null
if ($AdminEnabled) {
    for ($i = 0; $i -lt 20; $i++) {
        if (Get-NetTCPConnection -LocalPort $AdminPort -State Listen -ErrorAction SilentlyContinue) { break }
        Start-Sleep -Milliseconds 300
    }
    $adminPid = (Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*Gemini-PC-Agent*admin.py*" } |
        Sort-Object CreationDate -Descending | Select-Object -First 1).ProcessId
}

$watchdogRealPid = (Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*Gemini-PC-Agent*watchdog.py*" } |
    Sort-Object CreationDate -Descending | Select-Object -First 1).ProcessId
if ($watchdogRealPid) { $watchdogPid = $watchdogRealPid }

$tunnelPid = $null
if ($Mode -eq "cloudflare") {
    $tunnelPid = (Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue |
        Sort-Object CreationDate -Descending | Select-Object -First 1).ProcessId
}

# --- resolve the cloudflare quick-tunnel URL from the log --------------------
if ($Mode -eq "cloudflare") {
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 1
        $content = @()
        foreach ($f in @((Join-Path $Logs "tunnel.log"), (Join-Path $Logs "tunnel.err.log"))) {
            if (Test-Path $f) { $content += Get-Content $f -ErrorAction SilentlyContinue }
        }
        $match = $content | Select-String -Pattern 'https://[a-z0-9-]+\.trycloudflare\.com' | Select-Object -Last 1
        if ($match) {
            $publicUrl = ([regex]::Match($match.Line, 'https://[a-z0-9-]+\.trycloudflare\.com')).Value
            break
        }
    }
}

# --- write the URL -----------------------------------------------------------
$mcpUrl = $null
if ($publicUrl) {
    if ($env:GEMINI_AGENT_TOKEN) {
        # token as path prefix: works even when the client drops headers/query
        $mcpUrl = "$publicUrl/$($env:GEMINI_AGENT_TOKEN)/mcp"
    } else {
        $mcpUrl = "$publicUrl/mcp"
    }
    # UTF8 without BOM so the URL pastes cleanly into Gemini
    [System.IO.File]::WriteAllText($UrlFile, $mcpUrl, (New-Object System.Text.UTF8Encoding $false))
    # Clipboard: Set-Clipboard in PowerShell 5.1 uses delayed OLE rendering and
    # loses the data when this process exits. Use the native clip.exe instead.
    # Piping appends CRLF, so redirect a BOM-less temp file for an exact copy.
    try {
        $clipTmp = Join-Path $env:TEMP "gemini_clip_$([guid]::NewGuid().ToString('N')).txt"
        [System.IO.File]::WriteAllText($clipTmp, $mcpUrl, (New-Object System.Text.UTF8Encoding $false))
        cmd /c "clip < `"$clipTmp`"" | Out-Null
        Remove-Item $clipTmp -Force -ErrorAction SilentlyContinue
    } catch { }
}

@{ watchdog_pid = $watchdogPid; server_pid = $serverPid; admin_pid = $adminPid; tunnel_pid = $tunnelPid;
   port = $Port; admin_port = $AdminPort; mode = $Mode; url = $publicUrl } |
    ConvertTo-Json | Set-Content -Path $StateFile -Encoding UTF8

Write-Output "===SUMMARY==="
Write-Output "Mode: $Mode"
Write-Output "Watchdog: running  PID=$watchdogPid"
Write-Output "MCP_Server: running  PID=$serverPid  port=$Port"
if ($AdminEnabled) { Write-Output "Admin_UI: running  PID=$adminPid  http://127.0.0.1:$AdminPort (localhost only)" }
if ($Mode -eq "cloudflare") { Write-Output "Tunnel: running  PID=$tunnelPid" }
Write-Output "PublicURL: $publicUrl"
Write-Output "MCP_Endpoint: $mcpUrl"
Write-Output "Health: $publicUrl/health"
Write-Output "Auth: $(if ($env:GEMINI_AGENT_TOKEN) { 'token required' } else { 'NONE (open endpoint)' })"
Write-Output "Clipboard: MCP URL copied"
Write-Output "StateFile: $StateFile"
Write-Output "============="
