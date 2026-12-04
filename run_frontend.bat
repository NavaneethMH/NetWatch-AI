@echo off
cd /d "%~dp0frontend"
title NetWatch AI - Frontend
echo Starting NetWatch AI Frontend on 0.0.0.0:5173...
echo Network URL: http://192.168.31.155:5173
if not exist "node_modules\" (
    echo Installing node dependencies...
    call npm.cmd install
)
call npm.cmd run dev -- --host 0.0.0.0
if errorlevel 1 pause
