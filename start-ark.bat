@echo off
REM Ark v2 Startup Script
REM This starts the ark-core server that Obsidian plugin connects to

echo ========================================
echo Starting Ark v2 server...
echo ========================================
echo.

cd /d "%~dp0"

REM Check if uv is installed
where uv >nul 2>nul
if errorlevel 1 (
    echo ERROR: uv is not installed.
    echo.
    echo Please install uv first:
    echo   pip install uv
    echo.
    echo Or install with pipx:
    echo   pipx install uv
    echo.
    pause
    exit /b 1
)

echo The server will start on http://127.0.0.1:8650
echo Keep this window open while using Ark in Obsidian.
echo Press Ctrl+C to stop the server.
echo.

REM === 配置你的 vault 路径 ===
REM 把下面的路径改成你的 Obsidian vault 根目录
set VAULT_PATH=E:\零时

if not exist "%VAULT_PATH%\ark.toml" (
    echo ERROR: Cannot find ark.toml in %VAULT_PATH%
    echo.
    echo Please check:
    echo 1. The vault path is correct
    echo 2. ark.toml exists in your vault root directory
    echo.
    pause
    exit /b 1
)

REM Use uv to run with proper environment
python -m uv run --all-packages python -m ark_core serve --config "%VAULT_PATH%\ark.toml"

echo.
echo Server stopped.
pause
