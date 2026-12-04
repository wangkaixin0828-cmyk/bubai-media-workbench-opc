@echo off
setlocal
pushd "%~dp0"
if exist "runtime\python.exe" (
  "runtime\python.exe" -X utf8 -B "start.py" %*
) else (
  py -3 -X utf8 -B "start.py" %*
)
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
