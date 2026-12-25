@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "COMPILER=%~dp0..\track-compiler"
set "RESULT=1"
if not exist "%COMPILER%\pyproject.toml" (
  echo Cannot find track-compiler beside unreal-client. Extract the complete kit first.
  goto finish
)
where uv >nul 2>&1 || (
  echo Install uv, then reopen this file: https://docs.astral.sh/uv/getting-started/installation/
  goto finish
)
if not exist "%COMPILER%\.venv\Scripts\python.exe" echo First run: uv may download Python 3.13 and the track compiler dependencies.
uv run --project "%COMPILER%" --no-dev --python 3.13 python -B -X utf8 "%~dp0scripts\drive_ac.py" %*
set "RESULT=%ERRORLEVEL%"
:finish
if "%~1"=="" pause
exit /b %RESULT%
