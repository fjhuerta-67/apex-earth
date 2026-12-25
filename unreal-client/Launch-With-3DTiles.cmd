@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "RESULT=1"
set "EXE="
if exist "%~dp0Builds\Shipping\Windows\ApexEarth.exe" set "EXE=%~dp0Builds\Shipping\Windows\ApexEarth.exe"
if not defined EXE if exist "%~dp0Builds\Development\Windows\ApexEarth.exe" set "EXE=%~dp0Builds\Development\Windows\ApexEarth.exe"
if not defined EXE if exist "%~dp0ApexEarth.exe" set "EXE=%~dp0ApexEarth.exe"
if not defined EXE (
  echo Cannot find ApexEarth.exe. Build first with Build-Windows.cmd or place this script beside ApexEarth.exe.
  goto finish
)
echo APEX EARTH  /  Live Cesium ion 3D Tiles launcher
echo Credentials stay in this process only and are never saved to disk or echoed.
echo See docs\Google3DTiles.md for setup, billing and attribution terms.
echo.
if not defined APEX_CESIUM_ASSET_ID (
  set /p "APEX_CESIUM_ASSET_ID=Enter numeric Cesium ion Asset ID: "
)
echo(%APEX_CESIUM_ASSET_ID%| findstr /r "^[0-9][0-9]*$" >nul || (
  echo Invalid Asset ID. Expected a positive integer from your Cesium ion dashboard.
  goto finish
)
if not defined APEX_CESIUM_TOKEN (
  for /f "usebackq delims=" %%T in (`powershell -NoProfile -Command "$s = Read-Host 'Paste Cesium ion read-only access token (hidden)' -AsSecureString; $b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s); try { [Runtime.InteropServices.Marshal]::PtrToStringAuto($b) } finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }"`) do set "APEX_CESIUM_TOKEN=%%T"
)
if not defined APEX_CESIUM_TOKEN (
  echo No access token provided. Exiting without launching.
  goto finish
)
echo.
echo Launching Apex Earth with Cesium ion credentials scoped to this session.
echo In-game: press Esc ^> Road ^& atmosphere ^> Live Cesium scenery ^> On.
echo Use [ and ] to trim 3D tile height in 0.5 m steps.
"%EXE%" %*
set "RESULT=%ERRORLEVEL%"
:finish
set "APEX_CESIUM_TOKEN="
set "APEX_CESIUM_ASSET_ID="
if not "%RESULT%"=="0" if "%~1"=="" pause
endlocal & exit /b %RESULT%
