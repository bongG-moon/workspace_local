@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-InputCompatibilityTrial.ps1" -Mode compatibility
pause
