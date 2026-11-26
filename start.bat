@echo off
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
    py -3 app.py
) else (
    python app.py
)
if errorlevel 1 echo Startup failed. Install Python 3.10 or newer and check the error above.
pause
