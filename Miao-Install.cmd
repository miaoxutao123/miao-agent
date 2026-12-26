@echo off
setlocal
set "MIAO_SETUP_PY=%~dp0runtime\python.exe"
if not exist "%MIAO_SETUP_PY%" set "MIAO_SETUP_PY=%~dp0.venv\Scripts\python.exe"
if not exist "%MIAO_SETUP_PY%" (
  echo Missing Python runtime. Unpack the Windows portable package first.
  exit /b 1
)
if "%~1"=="" (
  echo Usage: Miao-Install.cmd install path-to-windows-x64.zip --sha256 trusted-digest
  echo Commands: status, check folder, install, rollback
  pause
  exit /b 0
)
"%MIAO_SETUP_PY%" -I -B -X utf8 "%~dp0scripts\install_rc.py" %*
