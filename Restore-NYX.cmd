@echo off
setlocal
cd /d "%~dp0" || exit /b 1
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0Install-NYX.ps1" -FromGitHub
if errorlevel 1 (
  echo NYX stopped. Review the error above.
  pause
  exit /b 1
)
