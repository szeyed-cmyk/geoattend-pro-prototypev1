@echo off
REM GeoAttend Pro - one-click start for Windows
REM Developer: Syed Abue Tayeb Al-Zeyed
REM   start.bat          normal mode   (http://127.0.0.1:8000)
REM   start.bat --demo   demo mode     (sample company, 50 employees, 30 days of history, one-click demo logins)
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python launcher "py" not found. Install Python 3.12 from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Creating virtual environment with Python 3.12 ...
  py -3.12 -m venv .venv 2>nul || py -3 -m venv .venv
  if errorlevel 1 (
    echo Could not create the virtual environment.
    pause
    exit /b 1
  )
)
if not exist ".venv\.deps-1.4.0" (
  echo Installing hash-checked dependencies, this takes a minute ...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install --require-hashes -r requirements.lock
  if errorlevel 1 (
    echo Dependency installation failed. See the messages above.
    pause
    exit /b 1
  )
  echo ok> ".venv\.deps-1.4.0"
)
if not exist ".env" (
  if /I "%~1"=="--demo" (
    ".venv\Scripts\python.exe" tools\make_env.py --demo
  ) else (
    ".venv\Scripts\python.exe" tools\make_env.py
    echo.
    echo On first launch, open the app and create your admin password.
  )
)
".venv\Scripts\python.exe" tools\run_server.py --open %*
endlocal
