@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0runtime\pythonw.exe" (
  start "" "%~dp0runtime\pythonw.exe" -E -s -B "%~dp0app.py"
  exit /b
)
set "PIANO_PYTHON=%USERPROFILE%\.dsh\venvs\music\Scripts\pythonw.exe"
if exist "%PIANO_PYTHON%" (
  start "" "%PIANO_PYTHON%" "%~dp0app.py"
) else (
  py -3 "%~dp0app.py"
  if errorlevel 1 pause
)
