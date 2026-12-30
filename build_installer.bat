@echo off
setlocal
cd /d "%~dp0"
echo ==========================================
echo   Fusync AI - Build Windows EXE (PyInstaller)
echo ==========================================
echo.
if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment not found. Run start_all_local.bat once first.
  pause
  exit /b 1
)

echo Installing build dependencies...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r backend\requirements.txt
".venv\Scripts\python.exe" -m pip install pyinstaller

echo.
echo Building FusyncAI.exe...
".venv\Scripts\python.exe" -m PyInstaller ^
  --noconfirm ^
  --clean ^
  --name "FusyncAI" ^
  --icon "assets\fusync-ai.ico" ^
  --windowed ^
  --add-data "frontend;frontend" ^
  --add-data "assets;assets" ^
  --add-data ".env.example;." ^
  --add-data "PASS_KEYS.md;." ^
  --hidden-import backend.app ^
  --hidden-import backend.db ^
  --hidden-import backend.providers ^
  --hidden-import backend.actions ^
  --hidden-import backend.passkeys ^
  --hidden-import backend.models_catalog ^
  --hidden-import gateway_server.app ^
  --hidden-import gateway_server.db ^
  --hidden-import gateway_server.auth ^
  --hidden-import desktop_app.seasonal ^
  --hidden-import desktop_app.auth_client ^
  --hidden-import desktop_app.desktop ^
  --hidden-import pynput.keyboard._win32 ^
  --hidden-import pynput.mouse._win32 ^
  --hidden-import pystray._win32 ^
  --collect-submodules webview ^
  desktop_main.py

if errorlevel 1 (
  echo.
  echo Build failed.
  pause
  exit /b 1
)

echo.
echo Build complete.
echo Output: %cd%\dist\FusyncAI\FusyncAI.exe
echo.
echo For OEM pre-installation, copy the dist\FusyncAI folder or create an installer from it.
pause
