@echo off
setlocal
cd /d "%~dp0"
echo ============================================================
echo   Fusync AI - Local Full-Stack Launcher
echo   Desktop API : http://127.0.0.1:5137
echo   Fusync ID   : http://127.0.0.1:5138
echo ============================================================
echo.
if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment...
  py -3 -m venv .venv
  if errorlevel 1 python -m venv .venv
)
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt -r gateway_server\requirements.txt
if errorlevel 1 ( echo Dependency install failed. & pause & exit /b 1 )

echo Initializing databases...
".venv\Scripts\python.exe" -c "import sys;sys.path.insert(0,'.');from backend import db;from gateway_server import db as gdb;db.init_db();gdb.init_db();print('DB OK:',db.get_machine_guid())"
if errorlevel 1 ( echo Database init failed. & pause & exit /b 1 )

echo.
echo Starting Gateway + Desktop app...
".venv\Scripts\python.exe" desktop_main.py
if errorlevel 1 ( echo Fusync AI exited with an error. & pause )
