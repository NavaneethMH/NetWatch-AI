@echo off
cd /d "%~dp0"
title NetWatch AI - Backend
echo Starting NetWatch AI Backend on 0.0.0.0:8000...
echo Network URL: http://192.168.31.155:8000
if exist "venv\Scripts\python.exe" (
    venv\Scripts\python.exe -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1
) else (
    python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1
)
if errorlevel 1 pause