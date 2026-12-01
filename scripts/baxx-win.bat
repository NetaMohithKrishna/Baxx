@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
for %%I in ("%SCRIPT_DIR%..") do set "BAXX_DIR=%%~fI"
cd /d "%BAXX_DIR%"

if "%BAXX_TOOL_GATE%"=="" set "BAXX_TOOL_GATE=enforce"
if "%HF_HUB_OFFLINE%"=="" set "HF_HUB_OFFLINE=1"

set "PY_BIN=%BAXX_DIR%\.venv\Scripts\python.exe"
if not exist "%PY_BIN%" set "PY_BIN=python"

if /I "%~1"=="--ui" (
    shift
    "%PY_BIN%" -m core.ui.server %*
) else (
    "%PY_BIN%" baxx.py %*
)
