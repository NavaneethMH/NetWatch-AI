@echo off
cd /d "%~dp0"
title NetWatch AI - Backend
echo Starting NetWatch AI Backend...
echo Local URL:  http://127.0.0.1:8000
echo Set NETWATCH_SSL_CERTFILE and NETWATCH_SSL_KEYFILE in backend\.env to serve HTTPS.
if exist "venv\Scripts\python.exe" (
    venv\Scripts\python.exe -m backend.run
) else (
    python -m backend.run
)
if errorlevel 1 pause
