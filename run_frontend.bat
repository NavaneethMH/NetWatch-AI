@echo off
setlocal
cd /d "%~dp0frontend"
title NetWatch AI - Frontend

:: The development server listens on this PC only. Start it with --lan to let
:: other devices on your network open it. That traffic is plain HTTP, so anyone
:: on the network can read the operator key when someone signs in. For other
:: devices, prefer run_production.bat with HTTPS (see docs\DEPLOYMENT.md).
set "VITE_HOST=127.0.0.1"
if /i "%~1"=="--lan" set "VITE_HOST=0.0.0.0"

if not exist "node_modules\" (
    echo Installing node dependencies...
    call npm.cmd install
)

if not "%VITE_HOST%"=="0.0.0.0" goto local_only
set "LAN_IP="
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "(Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | Select-Object -First 1).IPv4Address.IPAddress" 2^>nul`) do set "LAN_IP=%%i"
if not defined LAN_IP set "LAN_IP=YOUR-PC-IP"
echo Starting NetWatch AI Frontend on 0.0.0.0:5173, open to your network...
echo Local URL:   http://localhost:5173
echo Network URL: http://%LAN_IP%:5173
echo.
echo WARNING: this is plain HTTP. Anyone on the same network can read the
echo operator key when someone signs in from another device. Use it only on a
echo network you trust, and add http://%LAN_IP%:5173 to NETWATCH_CORS_ORIGINS.
echo.
goto start

:local_only
echo Starting NetWatch AI Frontend on 127.0.0.1:5173, this PC only...
echo Local URL: http://localhost:5173
echo To open it from other devices, start it with --lan.

:start
call npm.cmd run dev -- --host %VITE_HOST%
if errorlevel 1 pause
