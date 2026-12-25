@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0.." || exit /b 1
set "ROOT=%CD%"
set "PROJECT=%ROOT%\ApexEarth.uproject"
set "TARGET=Shipping"
set "EXTRAS=-compressed -nodebuginfo"
if /I "%~1"=="development" (
  set "TARGET=Development"
  set "EXTRAS="
)
if not "%~1"=="" if /I not "%~1"=="development" if /I not "%~1"=="shipping" if /I not "%~1"=="editor" (
  echo Usage: build_windows.cmd [shipping ^| development ^| editor]
  goto failed
)
set "OUT=%ROOT%\Builds\%TARGET%"
if not defined UE_ROOT set "UE_ROOT=%ProgramFiles%\Epic Games\UE_5.5"
set "BATCH=%UE_ROOT%\Engine\Build\BatchFiles"
set "EDITOR=%UE_ROOT%\Engine\Binaries\Win64\UnrealEditor-Cmd.exe"
if not exist "%EDITOR%" (
  echo Unreal Engine 5.5 not found. Install from Epic, or set UE_ROOT to the folder containing Engine.
  goto failed
)
if not exist "%BATCH%\Build.bat" goto failed
if not exist "%BATCH%\RunUAT.bat" goto failed
if not exist "%ROOT%\Plugins\CesiumForUnreal\CesiumForUnreal.uplugin" (
  if not exist "%UE_ROOT%\Engine\Plugins\Marketplace\CesiumForUnreal\CesiumForUnreal.uplugin" (
    call "%ROOT%\scripts\install_cesium.cmd" || goto failed
  )
)
if not exist "Content\Tracks" mkdir "Content\Tracks"
if not exist "Content\Cars" mkdir "Content\Cars"
if exist "..\track-compiler\compiled" (
  for /D %%S in ("..\track-compiler\compiled\*") do (
    if exist "%%S\meta.json" if exist "%%S\spline.bin" if exist "%%S\terrain.bin" (
      if not exist "Content\Tracks\%%~nxS" mkdir "Content\Tracks\%%~nxS"
      for %%F in (spline.bin terrain.bin meta.json) do (
        copy /Y "%%S\%%F" "Content\Tracks\%%~nxS\%%F" >nul || goto failed
      )
    )
  )
)
echo [1/3] Building the native editor modules...
call "%BATCH%\Build.bat" ApexEarthEditor Win64 Development -Project="%PROJECT%" -WaitMutex -NoHotReloadFromIDE || goto failed
echo [2/3] Preparing the level, scans and materials...
"%EDITOR%" "%PROJECT%" -run=pythonscript -script="%ROOT%\scripts\prepare_editor.py" -unattended -nop4 -nullrhi -nopause -nosound -stdout -FullStdOutLogOutput || goto failed
if not exist "%ROOT%\Content\Maps\ApexEarthMain.umap" goto failed
for %%M in (Asphalt Concrete Terrain Curb RoadPaint Steel Paint Solid Lamp Glass Catalog) do if not exist "%ROOT%\Content\Materials\M_%%M.uasset" goto failed
if /I "%~1"=="editor" goto editor
echo [3/3] Building and cooking Win64 %TARGET%...
call "%BATCH%\RunUAT.bat" BuildCookRun -project="%PROJECT%" -noP4 -installed -unattended -platform=Win64 -clientconfig=%TARGET% %EXTRAS% -build -cook -map=/Game/Maps/ApexEarthMain -stage -pak -iostore -prereqs -archive -archivedirectory="%OUT%" -utf8output || goto failed
if not exist "%OUT%\Windows\ApexEarth.exe" goto failed
echo Built "%OUT%\Windows\ApexEarth.exe"
powershell.exe -NoProfile -NonInteractive -Command "$p=Join-Path $env:OUT 'Windows'; $size=(Get-ChildItem -File -Recurse -LiteralPath $p | Measure-Object -Property Length -Sum).Sum; Write-Host ('Windows package: {0:N1} MiB' -f ($size/1MB))"
popd
exit /b 0
:editor
start "Apex Earth" "%UE_ROOT%\Engine\Binaries\Win64\UnrealEditor.exe" "%PROJECT%"
popd
exit /b 0
:failed
echo Build incomplete. Check the first error above and the Unreal logs in Saved\Logs.
popd
exit /b 1
