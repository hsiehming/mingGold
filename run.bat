@echo off
setlocal EnableExtensions
chcp 65001 >nul
title MingGold - Gold Intelligence Terminal
cd /d "%~dp0"

set "PORT=5000"
if defined MINGGOLD_PORT set "PORT=%MINGGOLD_PORT%"
set "APP_URL=http://127.0.0.1:%PORT%/"

REM ---------- Check Python ----------
set "PYTHON=python"
%PYTHON% -c "import sys" >nul 2>&1
if errorlevel 1 set "PYTHON=py -3"
%PYTHON% -c "import sys" >nul 2>&1
if errorlevel 1 goto NO_PYTHON

echo.
echo  ============================================================
echo   MingGold - Gold Intelligence Terminal
echo   URL: %APP_URL%
echo  ============================================================
echo.

REM ---------- Check dependencies ----------
%PYTHON% -c "import flask, pymysql, requests, apscheduler, tzdata" >nul 2>&1
if errorlevel 1 call :INSTALL_DEPS
if errorlevel 1 goto DEPS_FAILED

REM ---------- Open existing service ----------
%PYTHON% -c "import urllib.request; urllib.request.urlopen('%APP_URL%api/health', timeout=2)" >nul 2>&1
if not errorlevel 1 goto ALREADY_RUNNING

REM ---------- Start service ----------
if not defined MINGGOLD_OPEN_BROWSER set "MINGGOLD_OPEN_BROWSER=1"
echo [MingGold] Initializing database and market data...
echo [MingGold] The browser will open automatically when the service is ready.
echo [MingGold] First launch may take 10-30 seconds. Please wait.
echo.
%PYTHON% app.py
set "APP_EXIT=%ERRORLEVEL%"
echo.
if not "%APP_EXIT%"=="0" (
  echo [MingGold] Service exited with code %APP_EXIT%.
  echo [MingGold] Check the log: logs\minggold.log
  echo [MingGold] Common causes: MySQL is not running, wrong DB password, or port in use.
) else (
  echo [MingGold] Service stopped.
)
echo.
echo Press any key to close this window.
pause >nul
exit /b %APP_EXIT%

:INSTALL_DEPS
echo [MingGold] Missing dependencies detected. Installing...
%PYTHON% -m pip install --disable-pip-version-check -r requirements.txt
exit /b %ERRORLEVEL%

:ALREADY_RUNNING
echo [MingGold] Service is already running. No need to start it again.
if not defined MINGGOLD_OPEN_BROWSER set "MINGGOLD_OPEN_BROWSER=1"
if /i "%MINGGOLD_OPEN_BROWSER%"=="1" (
  echo [MingGold] Opening browser: %APP_URL%
  %PYTHON% -c "import sys, webbrowser; webbrowser.open(sys.argv[1])" "%APP_URL%"
)
echo [MingGold] If the browser does not open, visit: %APP_URL%
ping -n 5 127.0.0.1 >nul
exit /b 0

:NO_PYTHON
echo.
echo [MingGold] Python 3.10+ was not found.
echo Install Python and enable "Add Python to PATH".
echo Download: https://www.python.org/downloads/
echo.
echo Press any key to close this window.
pause >nul
exit /b 1

:DEPS_FAILED
echo.
echo [MingGold] Dependency installation failed. Please check your network and retry.
echo Manual command: %PYTHON% -m pip install -r requirements.txt
echo.
echo Press any key to close this window.
pause >nul
exit /b 1