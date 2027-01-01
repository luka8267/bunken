@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist "runtime\python.exe" goto incomplete
if not exist "app\restore.py" goto incomplete
"runtime\python.exe" -X utf8 -B -m restore
set "result=%errorlevel%"
pause
popd
exit /b %result%
:incomplete
echo Please extract the entire ZIP first.
pause
popd
exit /b 1
