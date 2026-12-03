# =============================================================================
#  Gemini PC Agent - First-Time Setup (Windows)
#
#  Run once after downloading/cloning:
#      powershell -ExecutionPolicy Bypass -File .\setup.ps1
# =============================================================================

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Output "=== Gemini PC Agent Setup ==="

# 1. Verify Python
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) {
    Write-Error "Python 3.11+ not found in PATH. Install Python from https://www.python.org/downloads/ first."
    exit 1
}
$ver = & $py -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
Write-Output "[1/5] Using Python $ver ($py)"

# 2. Create isolated .venv
$venvPy = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Output "[2/5] Creating virtual environment (.venv)..."
    & $py -m venv .venv
} else {
    Write-Output "[2/5] Virtual environment (.venv) already exists."
}

# 3. Install pinned dependencies
Write-Output "[3/5] Installing pinned dependencies from requirements.txt + requirements-windows.txt..."
& $venvPy -m pip install --upgrade pip -q
& $venvPy -m pip install -r (Join-Path $Root "requirements.txt") -q
& $venvPy -m pip install -r (Join-Path $Root "requirements-windows.txt") -q

# 4. Create config.json from config.example.json if missing
$cfgPath = Join-Path $Root "config.json"
$examplePath = Join-Path $Root "config.example.json"
if ((-not (Test-Path $cfgPath)) -and (Test-Path $examplePath)) {
    Copy-Item $examplePath $cfgPath
    Write-Output "[4/5] Created config.json from config.example.json."
} else {
    Write-Output "[4/5] config.json already exists (kept intact)."
}

# 5. Generate MCP & Admin tokens (user-only ACL)
Write-Output "[5/5] Ensuring secret tokens exist..."
if (-not (Test-Path (Join-Path $Root "secret-token.txt"))) {
    & (Join-Path $Root "new-token.ps1") | Select-String -NotMatch "^Token:"
}
if (-not (Test-Path (Join-Path $Root "admin-token.txt"))) {
    & (Join-Path $Root "new-token.ps1") -Admin | Select-String -NotMatch "^Token:"
}

Write-Output ""
Write-Output "=== Setup Complete! ==="
Write-Output "Next steps:"
Write-Output "  1. Start the agent:"
Write-Output "       powershell -ExecutionPolicy Bypass -File .\start.ps1 -Mode tailscale"
Write-Output "     (or -Mode cloudflare for temporary URL, or -Mode none for local-only)"
Write-Output "  2. Open Local Admin Dashboard:"
Write-Output "       http://127.0.0.1:8768  (login using token in admin-token.txt)"
Write-Output "  3. Paste the copied MCP URL into Gemini Web -> Settings -> Connected Apps -> Add custom app."
