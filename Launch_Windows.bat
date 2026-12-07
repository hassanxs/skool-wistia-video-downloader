@echo off
setlocal
cd /d "%~dp0"

where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw "download_videos_gui.py"
    exit /b 0
)

where pyw >nul 2>&1
if %errorlevel%==0 (
    start "" pyw -3 "download_videos_gui.py"
    exit /b 0
)

where python >nul 2>&1
if %errorlevel%==0 (
    start "" python "download_videos_gui.py"
    exit /b 0
)

where py >nul 2>&1
if %errorlevel%==0 (
    start "" py -3 "download_videos_gui.py"
    exit /b 0
)

echo ERROR: Python 3 was not found on PATH.
echo Please install Python 3 from https://www.python.org/downloads/
pause
exit /b 1
