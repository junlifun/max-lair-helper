@echo off
setlocal
cd /d "%~dp0"
set "MAXLAIR_TEST_UI=1"
set "MAXLAIR_MOCK_HARDWARE=1"
set "MAXLAIR_PORT=18790"
set "MAXLAIR_DATA_DIR=%~dp0test-data"
if not exist "%MAXLAIR_DATA_DIR%" mkdir "%MAXLAIR_DATA_DIR%"
if not exist "%MAXLAIR_DATA_DIR%\settings.json" (
  > "%MAXLAIR_DATA_DIR%\settings.json" echo {"capture":{"index":99},"pad":{"autostart":false}}
)
where pythonw.exe >nul 2>nul
if errorlevel 1 (
  echo ??? pythonw.exe????? Python 3.13 ?? Python ?? PATH?
  pause
  exit /b 1
)
start "" pythonw.exe "%~dp0app.py"
