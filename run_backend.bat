@echo off
setlocal
cd /d "%~dp0"
title NetWatch AI - Backend (development)

:: Development never uses the production database. It names its own, outside the
:: project folder (and so outside OneDrive), unless NETWATCH_DEV_DATABASE_URL is
:: already set here or in backend\.env. Real monitoring uses run_production.bat.
set "NETWATCH_ENV=development"
:: The backend port: NETWATCH_PORT from this shell or backend\.env, else 8470.
set "NW_PORT=%NETWATCH_PORT%"
if not defined NW_PORT for /f "tokens=1,* delims==" %%a in ('findstr /r /b /c:"[ ]*NETWATCH_PORT=." "backend\.env" 2^>nul') do set "NW_PORT=%%b"
if not defined NW_PORT set "NW_PORT=8470"
set "NW_PORT=%NW_PORT: =%"
if not defined NETWATCH_DEV_DATABASE_URL (
    findstr /r /b /c:"[ ]*NETWATCH_DEV_DATABASE_URL=." "backend\.env" >nul 2>&1 || set "NETWATCH_DEV_DATABASE_URL=sqlite:///%LOCALAPPDATA:\=/%/NetWatch/dev/netwatch-dev.db"
)

echo Starting NetWatch AI Backend (development)...
echo Local URL:  http://127.0.0.1:%NW_PORT%
echo The log names the development database it uses.
echo Set NETWATCH_SSL_CERTFILE and NETWATCH_SSL_KEYFILE in backend\.env to serve HTTPS.
if exist "venv\Scripts\python.exe" (
    venv\Scripts\python.exe -m backend.run
) else (
    python -m backend.run
)
if errorlevel 1 pause
