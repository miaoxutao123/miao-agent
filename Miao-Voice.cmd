@echo off
setlocal
cd /d "%~dp0"
if not defined MIAO_VOICE_PYTHON for %%P in (python.exe) do set "MIAO_VOICE_PYTHON=%%~$PATH:P"
if not defined MIAO_VOICE_PYTHON (
  echo Set MIAO_VOICE_PYTHON to the interpreter with offline speech support.
  pause
  exit /b 1
)
call "%~dp0Miao.cmd" --voice-python "%MIAO_VOICE_PYTHON%" %*
