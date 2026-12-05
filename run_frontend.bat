@echo off
setlocal
cd /d "%~dp0frontend"
title NetWatch AI - Frontend
set "LAN_IP="
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | Select-Object -First 1).IPv4Address.IPAddress" 2^>nul`) do set "LAN_IP=%%i"
if not defined LAN_IP set "LAN_IP=YOUR-PC-IP"
echo Starting NetWatch AI Frontend on 0.0.0.0:5173...
echo Local URL:   http://localhost:5173
echo Network URL: http://%LAN_IP%:5173
if not exist "node_modules\" (
    echo Installing node dependencies...
    call npm.cmd install
)
call npm.cmd run dev -- --host 0.0.0.0
if errorlevel 1 pause
