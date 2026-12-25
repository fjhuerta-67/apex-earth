@echo off
setlocal
call "%~dp0scripts\build_windows.cmd" %1
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" echo Build failed. Save the first error for troubleshooting.
pause
exit /b %RESULT%
