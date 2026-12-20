@echo off
cd /d "%~dp0"
if exist .venv\Scripts\python.exe (
  if not exist data\processed\research.db (
    echo Restoring the bundled demo research database...
    .venv\Scripts\python.exe scripts\init_demo_data.py
  )
  .venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
) else (
  echo Python virtual environment not found. See README.md / README_CN.md
  pause
)
