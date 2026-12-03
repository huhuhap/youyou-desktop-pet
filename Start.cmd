@echo off
setlocal
cd /d "%~dp0"
where pythonw.exe >nul 2>nul
if errorlevel 1 (
  echo Install Python for Windows and the packages in requirements.txt first.
  pause
  exit /b 1
)
start "" pythonw.exe "%~dp0companion.pyw"
