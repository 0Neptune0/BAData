@echo off
REM BAData one-click build. Double-click to run.
REM Real logic is in build.ps1; this wrapper just bypasses the execution policy.
setlocal
set "SCRIPT=%~dp0build.ps1"
powershell -NoProfile -ExecutionPolicy Bypass -File "%SCRIPT%" %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (echo [DONE] Command completed.) else (echo [FAILED] exit code %RC%, see build\logs.)
pause
exit /b %RC%
