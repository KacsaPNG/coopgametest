@echo off
setlocal
set PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe
if not exist "%PY%" set PY=python

echo Building dist\VaultEscape.exe ...
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed --name VaultEscape run.py
if errorlevel 1 goto :failed

echo.
echo Done. The single-file build is at: dist\VaultEscape.exe
exit /b 0

:failed
echo.
echo Build failed.
exit /b 1
