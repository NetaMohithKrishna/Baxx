# Baxx Core Windows Setup Script (PowerShell)
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BaseDir = Split-Path -Parent $ScriptDir
Set-Location $BaseDir

Write-Host "=========================================================="
Write-Host "               Baxx Windows Setup                         "
Write-Host "=========================================================="

$PyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $PyCmd) {
    $PyCmd = Get-Command py -ErrorAction SilentlyContinue
}
if (-not $PyCmd) {
    Write-Error "Python 3.10+ not found. Install Python 3.10+ first."
    exit 1
}

if (-not (Test-Path "$BaseDir\.venv")) {
    Write-Host "Creating virtual environment in .venv..."
    & $PyCmd.Source -m venv "$BaseDir\.venv"
}

$VenvPy = "$BaseDir\.venv\Scripts\python.exe"
$VenvPip = "$BaseDir\.venv\Scripts\pip.exe"

Write-Host "Installing dependencies..."
& $VenvPip install -r "$BaseDir\requirements.txt"

$env:BAXX_TOOL_GATE = "enforce"
$env:HF_HUB_OFFLINE = "1"
& $VenvPy "$BaseDir\scripts\setup_core.py"

Write-Host ""
Write-Host "[OK] Baxx Windows setup complete."
Write-Host "Run CLI        : .\scripts\baxx-win.bat"
Write-Host "Run Web UI     : .\scripts\baxx-win.bat --ui"
Write-Host "Full Isolation : Use 'docker compose up baxx-ui' via Docker Desktop (WSL2)"
