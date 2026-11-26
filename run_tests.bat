@echo off
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 (
    py -3 -m unittest discover -s tests -v
) else (
    python -m unittest discover -s tests -v
)
set "TEST_EXIT=%errorlevel%"
if not "%TEST_EXIT%"=="0" echo Tests failed. Review the output above.
pause
exit /b %TEST_EXIT%
