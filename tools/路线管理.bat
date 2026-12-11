@echo off
setlocal
cd /d "%~dp0.."
where pythonw.exe >nul 2>nul
if errorlevel 1 (
  echo Python not found. Install Python 3.13 or add pythonw.exe to PATH.
  pause
  exit /b 1
)
start "" pythonw.exe "%~dp0route_admin_gui.py"
