@echo off
setlocal
cd /d "%~dp0"
set "MIAO_PY=%~dp0runtime\python.exe"
if exist "%MIAO_PY%" if not exist "%SystemRoot%\System32\vcruntime140.dll" if not exist "%~dp0runtime\vcruntime140.dll" (
  echo Install the Microsoft Visual C++ x64 Runtime, then reopen Miao.
  echo https://aka.ms/vs/17/release/vc_redist.x64.exe
  pause
  exit /b 1
)
if not exist "%MIAO_PY%" set "MIAO_PY=%~dp0.venv\Scripts\python.exe"
if not exist "%MIAO_PY%" (
  echo Missing Python environment. See README.md for setup.
  pause
  exit /b 1
)
"%MIAO_PY%" -X utf8 "%~dp0scripts\studio.py" %*
if errorlevel 1 pause
