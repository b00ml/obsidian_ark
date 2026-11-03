@echo off
REM Ark Obsidian Plugin Build Script
REM This builds the plugin so it can be used in Obsidian

echo ========================================
echo Building Ark Obsidian Plugin
echo ========================================
echo.

cd /d "%~dp0"

echo [1/3] Installing dependencies...
call npm install
if errorlevel 1 (
    echo.
    echo ERROR: npm install failed
    pause
    exit /b 1
)

echo.
echo [2/3] Building plugin...
call npm run build
if errorlevel 1 (
    echo.
    echo ERROR: Build failed
    pause
    exit /b 1
)

echo.
echo [3/3] Build complete!
echo.
echo ========================================
echo Plugin built successfully!
echo ========================================
echo.
echo Next steps:
echo 1. Copy this folder to your vault's .obsidian/plugins/ark/
echo 2. Enable the Ark plugin in Obsidian settings
echo 3. Run start-ark.bat to start the server
echo.
pause
