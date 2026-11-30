@echo off
title Thor Mirror
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 goto :nopython

python -c "import av, pygame, numpy, sounddevice" >nul 2>&1
if not errorlevel 1 goto :run
echo Installing the Python packages, the first time only...
python -m pip install -r requirements.txt
if errorlevel 1 goto :failed

:run
start "" pythonw "%~dp0thor_mirror.py" %*
exit /b 0

:nopython
echo Python was not found.
echo Install it from https://www.python.org/downloads/
echo and tick "Add python.exe to PATH" during the install.
pause
exit /b 1

:failed
echo The packages could not be installed. Check your internet connection.
pause
exit /b 1
