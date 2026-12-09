@echo off
REM Build MyAdBlocker.exe (Windows). Run from this folder in a normal Command Prompt.
REM Requires Python 3 for Windows (python.org) on PATH.

python -m pip install -r requirements.txt || goto :error
python -m pytest -q || goto :error
python make_icons.py || goto :error

pyinstaller --onefile --windowed --uac-admin --icon=icon.ico --name MyAdBlocker ^
  --add-data "assets;assets" --hidden-import pystray._win32 main.py || goto :error

echo.
echo Done: dist\MyAdBlocker.exe
goto :eof

:error
echo Build failed.
exit /b 1
