@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0backup-data.ps1"
if errorlevel 1 echo [ERROR] Backup failed. Check the message above.
pause
