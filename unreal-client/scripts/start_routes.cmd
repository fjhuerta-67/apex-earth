@echo off
setlocal
pushd "%~dp0..\..\track-compiler" || exit /b 1
where uv >nul 2>&1 || (
  echo Install uv first: https://docs.astral.sh/uv/getting-started/installation/
  popd
  exit /b 1
)
echo Keep this terminal open while planning new stages. Ctrl+C stops the local compiler.
uv run --no-dev --python 3.13 python -m uvicorn track_compiler.server:app --host 127.0.0.1 --port 8000
set "RESULT=%ERRORLEVEL%"
popd
exit /b %RESULT%
