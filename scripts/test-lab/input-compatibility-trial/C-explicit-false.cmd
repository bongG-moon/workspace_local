@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-InputCompatibilityTrial.ps1" -Mode explicit-false
pause
