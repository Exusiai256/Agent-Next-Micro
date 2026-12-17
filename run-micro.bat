@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 goto no_python

python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if errorlevel 1 goto old_python

python -c "import openai" >nul 2>nul
if errorlevel 1 goto install_deps
goto run

:install_deps
echo Installing dependencies...
python -m pip install -r requirements.txt
if errorlevel 1 goto install_failed

:run
python micro.py
exit /b %errorlevel%

:old_python
echo Python 3.8 or newer is required.
pause
exit /b 1

:install_failed
echo Failed to install dependencies. Check your network or install manually:
echo     python -m pip install -r requirements.txt
pause
exit /b 1

:no_python
echo Python was not found. Install Python 3.8 from the official download page.
echo During setup, enable "Add python.exe to PATH".
echo.
start "" "https://www.python.org/downloads/windows/"
pause
exit /b 1
