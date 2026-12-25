@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
where py >nul 2>&1 && goto pythonlauncher
where uv >nul 2>&1 && goto uvlauncher
echo Install Python 3.11 or newer with the Windows launcher, or install uv.
set "RESULT=1"
goto finish
:pythonlauncher
py -3 -B scripts\garage.py
set "RESULT=%ERRORLEVEL%"
goto finish
:uvlauncher
uv run --no-project --python 3.13 python -B scripts\garage.py
set "RESULT=%ERRORLEVEL%"
:finish
popd
pause
exit /b %RESULT%
