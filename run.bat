@echo off
rem Запуск приложения. Если есть локальное окружение .venv — используется оно.
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" main.py
) else (
    python main.py
)
endlocal
