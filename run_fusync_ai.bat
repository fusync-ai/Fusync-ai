@echo off
setlocal
cd /d "%~dp0"
echo ==========================================
echo   Fusync AI - Fusync All-in-One PC
echo ==========================================
echo.
if not exist ".venv\Scripts\python.exe" (
  echo [1/3] Creating virtual environment...
  py -3 -m venv .venv
  if errorlevel 1 (
    echo Failed to create venv with py launcher. Trying python...
    python -m venv .venv
  )
)
echo [2/3] Installing/updating dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt -r gateway_server\requirements.txt
if errorlevel 1 (
  echo.
  echo Dependency install failed. Check your internet connection and try again.
  pause
  exit /b 1
)
echo [3/3] Starting Fusync AI desktop + Fusync ID Gateway...
".venv\Scripts\python.exe" desktop_main.py
if errorlevel 1 (
  echo.
  echo Fusync AI exited with an error.
  pause
)
