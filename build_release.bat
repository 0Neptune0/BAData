@echo off
call "%~dp0build.bat" -Mode Release %*
exit /b %ERRORLEVEL%
