@echo off
setlocal
cd /d "%~dp0"
title AlphaResearch AI - Install and Start

echo ==========================================
echo AlphaResearch AI - Complete Setup
echo ==========================================
echo.
if not exist ".venv\Scripts\python.exe" (
  echo [1/4] Creating isolated Python environment...
  py -3.12 -m venv .venv 2>nul
  if errorlevel 1 py -3 -m venv .venv
  if errorlevel 1 (
    echo ERROR: Python 3.11 or newer was not found.
    echo Please install Python and enable the Python launcher.
    pause
    exit /b 1
  )
)
echo [2/4] Installing required Python packages...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements-app.txt
if errorlevel 1 (
  echo.
  echo ERROR: Installation failed. Check your internet and the Python error above.
  echo No source code or financial data was removed.
  pause
  exit /b 1
)
if not exist "data\processed\research.db" (
  echo [3/4] Restoring the bundled demo research database...
  ".venv\Scripts\python.exe" scripts\init_demo_data.py
  if errorlevel 1 (
    echo ERROR: Demo database initialization failed.
    pause
    exit /b 1
  )
)
echo [4/4] Checking Python imports and dataset...
".venv\Scripts\python.exe" -c "from src.agentic import finance, store, tools, workflow, data_scope; import app; print('MODULE IMPORT OK'); print('FILINGS:', app.health()['filings'])"
if errorlevel 1 (
  echo.
  echo ERROR: Verification failed. Copy the error text and share it.
  pause
  exit /b 1
)
echo.
echo ==========================================
echo OPEN IN YOUR BROWSER: http://127.0.0.1:8000
echo Press CTRL+C here to stop the server.
echo ==========================================
echo.
".venv\Scripts\python.exe" -m uvicorn app:app --host 127.0.0.1 --port 8000
pause
