@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: Website Python environment was not found.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m src.minecraft_console_agent
if errorlevel 1 (
    echo.
    echo Minecraft console agent stopped with an error.
    pause
)

endlocal
