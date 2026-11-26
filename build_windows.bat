@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
  echo Install 64-bit Python 3.12 first from python.org.
  exit /b 1
)
py -3.12 -m venv .build-venv || exit /b 1
call .build-venv\Scripts\activate.bat || exit /b 1
python -m pip install -r requirements-desktop.txt || exit /b 1
python -m unittest discover -s tests -q || exit /b 1
python -m PyInstaller --noconfirm --clean --windowed --icon assets\app.ico --onedir --name TakeoutManager --add-data "web;web" --collect-all PIL --collect-all tzdata --collect-all webview desktop.py || exit /b 1
python -m PyInstaller --noconfirm --clean --windowed --icon assets\app.ico --onefile --name TakeoutManagerPortable --add-data "web;web" --collect-all PIL --collect-all tzdata --collect-all webview desktop.py || exit /b 1
echo Built dist\TakeoutManager\TakeoutManager.exe and dist\TakeoutManagerPortable.exe
echo Optional installer: compile installer.iss with Inno Setup.
pause
