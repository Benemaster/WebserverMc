@echo off
setlocal
cd /d "%~dp0"

if not exist "Caddyfile" (
    echo ERROR: Caddyfile was not found. Keep this script in the project root.
    pause
    exit /b 1
)

where caddy >nul 2>nul
if errorlevel 1 (
    echo ERROR: caddy.exe was not found on PATH.
    echo Install Caddy or add its folder to PATH, then try again.
    pause
    exit /b 1
)

echo Starting Caddy with the project Caddyfile.
echo Keep this window open while Caddy is running.
echo Start the website separately with start_server.bat.
caddy run --config "%~dp0Caddyfile"

if errorlevel 1 (
    echo.
    echo Caddy stopped with an error.
    pause
)

endlocal
