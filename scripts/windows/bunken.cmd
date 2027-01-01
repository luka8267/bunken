@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist "runtime\python.exe" goto incomplete
if not exist "app\bunken_backup\windows.py" goto incomplete
if not exist "app\drive-profile.json" goto incomplete
if not exist "tools\restic.exe" goto incomplete
if not exist "tools\rclone.exe" goto incomplete
"runtime\python.exe" -X utf8 -B -m bunken_backup.windows
set "result=%errorlevel%"
if not "%result%"=="0" pause
popd
exit /b %result%
:incomplete
echo Extract the full ZIP before starting bunken.
pause
popd
exit /b 1
