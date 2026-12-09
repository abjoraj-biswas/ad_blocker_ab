@echo off
REM Build dist\MyAdBlocker\MyAdBlocker.exe (Windows).
REM
REM   build.bat
REM
REM Needs Python 3.10+ from python.org (with "tcl/tk" ticked, the default).
REM Override the interpreter with:  set PYTHON=C:\path\to\python.exe
REM To also build the installer, install Inno Setup 6 and run:
REM   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\MyAdBlocker.iss
setlocal
cd /d "%~dp0"

if "%PYTHON%"=="" set PYTHON=py -3
if not exist .venv\Scripts\python.exe (
  echo ==^> Creating virtualenv
  %PYTHON% -m venv .venv || goto :error
)
set VPY=.venv\Scripts\python.exe

echo ==^> Installing requirements
%VPY% -m pip install -q --upgrade pip || goto :error
%VPY% -m pip install -q -r requirements.txt || goto :error

echo ==^> Running tests (shared + Windows)
%VPY% -m pytest -q ..\desktop-shared\tests || goto :error
%VPY% -m pytest -q tests || goto :error

echo ==^> Generating icons
%VPY% make_icons.py || goto :error

echo ==^> Building MyAdBlocker.exe
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
REM The spec = --windowed --uac-admin --icon icon.ico, plus ..\desktop-shared bundled in.
%VPY% -m PyInstaller --noconfirm --clean MyAdBlocker.spec || goto :error

echo.
echo Done: %CD%\dist\MyAdBlocker\MyAdBlocker.exe
echo Installer: run Inno Setup on installer\MyAdBlocker.iss
exit /b 0

:error
echo.
echo BUILD FAILED (see the messages above)
exit /b 1
