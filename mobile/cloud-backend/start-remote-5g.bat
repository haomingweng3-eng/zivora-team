@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-local.ps1" -Remote
if errorlevel 1 (
    echo.
    echo [ERROR] 5G Remote mode startup failed. Check the message above.
)
echo.
pause
