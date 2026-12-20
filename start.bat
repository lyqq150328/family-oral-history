@echo off
setlocal
cd /d "%~dp0"

set "VENV_DIR=.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

if not exist "%VENV_PY%" (
  echo [setup] Creating local virtual environment ...
  python -m venv "%VENV_DIR%" >nul 2>nul
  if errorlevel 1 (
    py -3 -m venv "%VENV_DIR%"
  )
  if errorlevel 1 (
    echo [error] Failed to create .venv. Please install Python 3.10+ and retry.
    pause
    exit /b 1
  )
)

"%VENV_PY%" -c "import fastapi, uvicorn, python_multipart" >nul 2>nul
if errorlevel 1 (
  echo [setup] Installing dependencies ...
  "%VENV_PY%" -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo [error] Dependency installation failed. Check your network and retry.
    pause
    exit /b 1
  )
)

echo [start] Family Oral History MVP -^> http://localhost:8000
"%VENV_PY%" -m backend.app --open
if errorlevel 1 pause
