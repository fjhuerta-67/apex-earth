@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "RESULT=1"
where uv >nul 2>&1 || (
  echo Install uv first: https://docs.astral.sh/uv/getting-started/installation/
  goto finish
)
if not exist "..\track-compiler\pyproject.toml" (
  echo Extract the whole source kit. Keep track-compiler next to unreal-client.
  goto finish
)
echo First run may install Python and support packages. Car files stay local.
uv run --no-dev --python 3.13 --project "..\track-compiler" python -B -X utf8 "scripts\import_car.py" %*
set "RESULT=%ERRORLEVEL%"
:finish
popd
if "%~1"=="" pause
exit /b %RESULT%
