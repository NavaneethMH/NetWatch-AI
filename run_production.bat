@echo off
setlocal
cd /d "%~dp0"
title NetWatch AI - Production

:: Serves the API and the built dashboard from one process. See docs\DEPLOYMENT.md.
set "PYTHON=python"
if exist "venv\Scripts\python.exe" set "PYTHON=venv\Scripts\python.exe"

if not exist "frontend\dist\index.html" (
    echo The dashboard has not been built yet. In the frontend folder, run:
    echo     npm ci
    echo     npm run build
    pause
    exit /b 1
)

set "NETWATCH_ENV=production"
"%PYTHON%" -m backend.run
if errorlevel 1 pause
