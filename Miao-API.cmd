@echo off
setlocal
cd /d "%~dp0"
set "MIAO_PY=%~dp0runtime\python.exe"
if not exist "%MIAO_PY%" set "MIAO_PY=%~dp0.venv\Scripts\python.exe"
if not exist "%MIAO_PY%" (
  echo Missing Python runtime. Unpack the Windows portable package first.
  pause
  exit /b 1
)
"%MIAO_PY%" -B -X utf8 "%~dp0scripts\gateway_setup.py" %*
set "RC=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %RC%
