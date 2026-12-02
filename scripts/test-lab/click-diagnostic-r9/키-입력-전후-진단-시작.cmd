@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-ClickTrace.ps1" -Mode detail -KeyboardBoundaryTrace
pause
