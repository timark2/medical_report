```bat
@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: Virtual environment .venv not found.
    echo Run this command first:
    echo python -m venv .venv
    pause
    exit /b 1
)

if not exist "requirements-web.txt" (
    echo ERROR: requirements-web.txt not found.
    pause
    exit /b 1
)

if not exist "web_app.py" (
    echo ERROR: web_app.py not found.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install -r requirements-web.txt
if errorlevel 1 (
    echo ERROR: Failed to install web dependencies.
    pause
    exit /b 1
)

set "MEDREPORT_WEB_HOST=0.0.0.0"
".venv\Scripts\python.exe" web_app.py

pause
```