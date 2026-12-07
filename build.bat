@echo off
rem Builds ThorMirror.exe on this PC (needs Python, only for building).
rem The result is in the "package\ThorMirror" folder and in a zip.
title Build Thor Mirror
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 goto :nopython

echo [1/4] Installing the Python packages...
python -m pip install --upgrade -r requirements.txt pyinstaller
if errorlevel 1 goto :failed

echo [2/4] Building ThorMirror.exe...
python -m PyInstaller --noconfirm --clean --windowed --noupx --name ThorMirror --collect-binaries av --collect-submodules av --collect-data _sounddevice_data --icon docs\icon.ico --add-data "docs\icon-64.png;docs" thor_mirror.py
if errorlevel 1 goto :failed

echo [3/4] Downloading adb (Android SDK Platform Tools)...
if exist pt rmdir /s /q pt
powershell -NoProfile -Command "Invoke-WebRequest 'https://dl.google.com/android/repository/platform-tools-latest-windows.zip' -OutFile pt.zip; Expand-Archive pt.zip -DestinationPath pt -Force"
if errorlevel 1 goto :failed

echo [4/4] Making the zip...
if exist package rmdir /s /q package
mkdir package\ThorMirror\licenses
xcopy /e /i /q /y dist\ThorMirror package\ThorMirror >nul
copy /y pt\platform-tools\adb.exe package\ThorMirror\ >nul
copy /y pt\platform-tools\AdbWinApi.dll package\ThorMirror\ >nul
copy /y pt\platform-tools\AdbWinUsbApi.dll package\ThorMirror\ >nul
copy /y release\* package\ThorMirror\ >nul
if exist thor-mirror-server.jar copy /y thor-mirror-server.jar package\ThorMirror\ >nul
if not exist thor-mirror-server.jar echo Note: thor-mirror-server.jar is missing. Run build-server.bat first for sound and control.
copy /y LICENSE package\ThorMirror\licenses\ThorMirror-LICENSE.txt >nul
copy /y licenses\* package\ThorMirror\licenses\ >nul
if exist pt\platform-tools\NOTICE.txt copy /y pt\platform-tools\NOTICE.txt package\ThorMirror\licenses\platform-tools-NOTICE.txt >nul
powershell -NoProfile -Command "Compress-Archive -Path package\ThorMirror -DestinationPath ThorMirror-windows.zip -Force"
if errorlevel 1 goto :failed

echo.
echo Done: ThorMirror-windows.zip
echo Test it from: package\ThorMirror\ThorMirror.exe
pause
exit /b 0

:nopython
echo Python was not found. Install it from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH". Python is only needed to build.
pause
exit /b 1

:failed
echo.
echo The build stopped. Read the messages above.
pause
exit /b 1
