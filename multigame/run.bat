@echo off
setlocal
set "PY=python"
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
"%PY%" "%~dp0run.py" %*
endlocal
