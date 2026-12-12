@echo off
setlocal
set "CAPCUT_PYTHON=%~dp0..\..\..\..\python_embeded\python.exe"
if not exist "%CAPCUT_PYTHON%" (
  echo ComfyUI embedded Python was not found 1>&2
  exit /b 1
)
"%CAPCUT_PYTHON%" "%~dp0ffprobe.py" %*
exit /b %ERRORLEVEL%
