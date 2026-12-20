#!/usr/bin/env bash
# 家声 · 家族口述史 MVP —— macOS / Linux / Git Bash 一键启动
set -euo pipefail
cd "$(dirname "$0")"

if [ -x ".venv/Scripts/python.exe" ]; then
  VENV_PY=".venv/Scripts/python.exe"
elif [ -x ".venv/bin/python" ]; then
  VENV_PY=".venv/bin/python"
else
  PYTHON_BIN="${PYTHON:-python3}"
  if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    PYTHON_BIN="python"
  fi
  if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "[error] Python 3.10+ not found." >&2
    exit 1
  fi
  echo "[setup] Creating local virtual environment ..."
  "$PYTHON_BIN" -m venv .venv
  if [ -x ".venv/Scripts/python.exe" ]; then
    VENV_PY=".venv/Scripts/python.exe"
  else
    VENV_PY=".venv/bin/python"
  fi
fi

if ! "$VENV_PY" -c "import fastapi, uvicorn, python_multipart" >/dev/null 2>&1; then
  echo "[setup] Installing dependencies ..."
  "$VENV_PY" -m pip install --disable-pip-version-check -r requirements.txt
fi

echo "[start] Family Oral History MVP -> http://localhost:8000"
exec "$VENV_PY" -m backend.app --open
