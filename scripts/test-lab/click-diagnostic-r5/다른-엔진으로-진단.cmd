@echo off
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -File "%~dp0Start-Runtime-Comparison.ps1"
if errorlevel 1 pause
