@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
  echo Python for Windows is required. Install Python 3 from python.org and try again.
  pause
  exit /b 1
)
if not exist ".mt5-venv\Scripts\python.exe" (
  echo Setting up the local connector for the first time. This needs internet access.
  py -3 -m venv .mt5-venv
  if errorlevel 1 goto failed
)
".mt5-venv\Scripts\python.exe" -c "import MetaTrader5" >nul 2>&1
if errorlevel 1 (
  echo Installing the official MetaTrader5 Python package for the local connector...
  ".mt5-venv\Scripts\python.exe" -m pip install -r requirements-mt5.txt
  if errorlevel 1 goto failed
  ".mt5-venv\Scripts\python.exe" -c "import MetaTrader5" >nul 2>&1
  if errorlevel 1 goto failed
)
start "" "%CD%\.mt5-venv\Scripts\pythonw.exe" "%CD%\mt5_setup.pyw"
exit /b 0
:failed
echo Setup failed. Check internet access and your 64-bit Windows Python installation.
pause
exit /b 1
