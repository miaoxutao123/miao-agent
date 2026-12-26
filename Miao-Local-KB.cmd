@echo off
setlocal
cd /d "%~dp0"
if not defined MIAO_CPU_PYTHON for %%P in (python.exe) do set "MIAO_CPU_PYTHON=%%~$PATH:P"
if not defined MIAO_CPU_PYTHON (
  echo Set MIAO_CPU_PYTHON to the interpreter with CPU inference support.
  pause
  exit /b 1
)
if exist ".runtime\b6-deps" (
  call "%~dp0Miao.cmd" --cpu-python "%MIAO_CPU_PYTHON%" --deps ".runtime\b6-deps" --multimodal %*
) else (
  call "%~dp0Miao.cmd" --cpu-python "%MIAO_CPU_PYTHON%" --multimodal %*
)
