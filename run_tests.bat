@echo off
rem Запуск автотестов (стандартный unittest, дополнительные пакеты не нужны).
setlocal
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m unittest discover -s tests -t . -v
) else (
    python -m unittest discover -s tests -t . -v
)
endlocal
