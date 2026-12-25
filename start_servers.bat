@echo off
setlocal
cls

echo ========================================================
echo           NetWatch AI - Launching Development Servers
echo ========================================================
echo.

cd /d "%~dp0"

:: Both servers listen on this PC only. Start with --lan to let other devices on
:: your network open the dashboard over plain HTTP (see run_frontend.bat).
set "LAN_ARG="
if /i "%~1"=="--lan" set "LAN_ARG=--lan"

:: 1. Launch Backend Server in new window
echo [1/2] Starting Backend Server (FastAPI on 127.0.0.1:8000)...
start "NetWatch AI - Backend" "%~dp0run_backend.bat"

:: Wait 3 seconds
ping -n 4 127.0.0.1 >nul

:: 2. Launch Frontend Dev Server in new window
if defined LAN_ARG (
    echo [2/2] Starting Frontend Dev Server ^(Vite on 0.0.0.0:5173, open to your network^)...
) else (
    echo [2/2] Starting Frontend Dev Server ^(Vite on 127.0.0.1:5173, this PC only^)...
)
start "NetWatch AI - Frontend" "%~dp0run_frontend.bat" %LAN_ARG%

:: Wait 3 seconds
ping -n 4 127.0.0.1 >nul

:: 3. Open browser
echo.
echo [3/3] Opening Dashboard in browser (http://localhost:5173)...
start http://localhost:5173

echo.
echo ========================================================
echo   NetWatch AI servers have been launched!
echo     - Local Dashboard:   http://localhost:5173
echo     - Backend API:       http://localhost:8000
if defined LAN_ARG (
    echo     - Network Dashboard: see the Frontend window for the address.
    echo   Plain HTTP: anyone on this network can read the operator key
    echo   when someone signs in from another device.
) else (
    echo   Other devices cannot open it. Start with --lan to allow that.
)
echo.
echo   Keep both server windows open while using NetWatch AI.
echo ========================================================
echo.
ping -n 6 127.0.0.1 >nul
exit /b 0
