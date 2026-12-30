@echo off
setlocal
pushd "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -I -B -m skyfall desktop
) else (
    powershell.exe -NoProfile -File ".\scripts\Start-Skyfall.ps1"
)
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
