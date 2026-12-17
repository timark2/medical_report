@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo ERROR: Virtual environment .venv not found. Run: python -m venv .venv
    pause
    exit /b 1
)

if not exist "tools\make_apk_qr.py" (
    echo ERROR: tools\make_apk_qr.py not found.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" tools\make_apk_qr.py
if errorlevel 1 (
    echo ERROR: QR generation failed.
    pause
    exit /b 1
)

start "" "data\qr\MedReport-APK-QR.png"

echo QR opened. Run run_mobile.bat before scanning.
pause
