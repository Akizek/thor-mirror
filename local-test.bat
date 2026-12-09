@echo off
rem ============================================================
rem  Thor Mirror - local test, nothing installed on Windows.
rem  The first time, downloads a portable Python and adb into the
rem  "tools" folder of this project, then opens the app.
rem  To remove everything: delete the folder.
rem ============================================================
title Thor Mirror - local test
cd /d "%~dp0"
setlocal

set "PYVER=3.12.8"
set "PYDIR=%~dp0tools\python"
set "PY=%PYDIR%\tools\python.exe"
set "PYW=%PYDIR%\tools\pythonw.exe"

rem ---------- 1. Portable Python ----------
if exist "%PY%" goto :have_python
echo [1/3] Downloading a portable Python %PYVER% (about 15 MB)...
if not exist tools mkdir tools
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest 'https://www.nuget.org/api/v2/package/python/%PYVER%' -OutFile 'tools\python.zip'; Expand-Archive 'tools\python.zip' -DestinationPath 'tools\python' -Force; Remove-Item 'tools\python.zip'"
if not exist "%PY%" goto :setup_failed
:have_python

rem ---------- 2. Python packages ----------
"%PY%" -c "import av, pygame, numpy, sounddevice, PyInstaller" >nul 2>&1
if not errorlevel 1 goto :have_packages
echo [2/3] Installing the packages in the portable Python (1-2 minutes)...
"%PY%" -m ensurepip --upgrade >nul 2>&1
"%PY%" -m pip install --upgrade pip >nul
"%PY%" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :setup_failed
:have_packages

rem ---------- 3. adb ----------
if exist adb.exe goto :have_adb
echo [3/3] Downloading adb (Android SDK Platform Tools)...
powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest 'https://dl.google.com/android/repository/platform-tools-latest-windows.zip' -OutFile 'tools\pt.zip'; Expand-Archive 'tools\pt.zip' -DestinationPath 'tools\pt' -Force; Remove-Item 'tools\pt.zip'"
copy /y tools\pt\platform-tools\adb.exe . >nul
copy /y tools\pt\platform-tools\AdbWinApi.dll . >nul
copy /y tools\pt\platform-tools\AdbWinUsbApi.dll . >nul
if not exist adb.exe goto :setup_failed
:have_adb

rem ---------- Console part: borrowed from the installed Thor Mirror ----------
if not exist thor-mirror-server.jar if exist "%LOCALAPPDATA%\Programs\Thor Mirror\thor-mirror-server.jar" (
    copy /y "%LOCALAPPDATA%\Programs\Thor Mirror\thor-mirror-server.jar" . >nul
)

rem ---------- Start the app, without this black window ----------
if not exist "%PYW%" set "PYW=%PY%"
start "" "%PYW%" "%~dp0thor_mirror.py" %*
exit /b 0

:setup_failed
echo.
echo The setup stopped. Check your internet connection, then run
echo local-test.bat again. Send the messages above if it keeps failing.
pause
exit /b 1
