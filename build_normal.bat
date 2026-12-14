@echo off
call "%~dp0build.bat" -Mode Normal %*
exit /b %ERRORLEVEL%
