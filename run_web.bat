@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Не найдено виртуальное окружение .venv
  echo Сначала выполните: python -m venv .venv
  echo Затем: .venv\Scripts\python -m pip install -r requirements-web.txt
  pause
  exit /b 1
)
.venv\Scripts\python.exe -m pip install -r requirements-web.txt
if errorlevel 1 pause & exit /b 1
.venv\Scripts\python.exe web_app.py
pause
