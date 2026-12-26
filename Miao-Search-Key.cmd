@echo off
setlocal
cd /d "%~dp0"
set "MIAO_PY=%~dp0runtime\python.exe"
if not exist "%MIAO_PY%" set "MIAO_PY=%~dp0.venv\Scripts\python.exe"
"%MIAO_PY%" -I -B -X utf8 "%~dp0scripts\anysearch_key.py"
if errorlevel 1 pause
