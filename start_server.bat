@echo off
setlocal
cd /d "%~dp0"

if not exist "wsgi.py" (
    echo ERROR: wsgi.py was not found. Keep this file in the project root.
    pause
    exit /b 1
)

if not exist "requirements.txt" (
    echo ERROR: requirements.txt was not found.
    pause
    exit /b 1
)

if not exist "data\server_editions.json" (
    echo ERROR: data\server_editions.json was not found.
    echo Copy the complete website project to this folder.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating Python environment...
    py -3.12 -m venv .venv
    if errorlevel 1 (
        echo ERROR: Could not create the environment. Install Python 3.12 with the Python Launcher.
        pause
        exit /b 1
    )
)

echo Installing or updating website requirements...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo ERROR: Dependency installation failed.
    pause
    exit /b 1
)

echo Starting website at http://127.0.0.1:8000
echo Keep this window open while the website is running.
".venv\Scripts\python.exe" -m waitress --listen=127.0.0.1:8000 wsgi:app

if errorlevel 1 (
    echo.
    echo The web server stopped with an error.
    pause
)

endlocal
