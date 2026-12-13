@echo off
rem ============================================================
rem  Onkyo TX-NR616 panel - launcher for Windows
rem  Usage:  start_panel.bat [receiver-IP]
rem  Default IP: 192.168.1.34 (pass an argument to override)
rem ============================================================
setlocal
cd /d "%~dp0"
set "HOST=%~1"
set "HOST_OPTION=--default-host"
if not "%HOST%"=="" set "HOST_OPTION=--host"
if "%HOST%"=="" set "HOST=192.168.1.34"
set "MEDIA=%~dp0media"
if not exist "%MEDIA%" mkdir "%MEDIA%"

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found on PATH. Install Python 3.8 or later, or update your PATH.
  pause
  exit /b 1
)

start "" http://127.0.0.1:8770/
python onkyo_web.py %HOST_OPTION% "%HOST%" --media "%MEDIA%" --ui-port 8770 --media-port 8765 --bind 127.0.0.1 --media-bind 0.0.0.0
pause
