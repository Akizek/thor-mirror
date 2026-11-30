@echo off
rem Shows both screens of the AYN Thor at once (top above bottom).
rem Add --layout side after "both" for side by side.
start "" "%~dp0ThorMirror.exe" --screen both %*
