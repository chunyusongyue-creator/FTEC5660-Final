#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
if [ -f .venv/bin/activate ]; then
  . .venv/bin/activate
fi
if [ ! -f data/processed/research.db ]; then
  python scripts/init_demo_data.py
fi
python -m uvicorn app:app --host 127.0.0.1 --port 8000
