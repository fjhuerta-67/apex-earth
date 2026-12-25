@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0.." || exit /b 1
if exist "Plugins\CesiumForUnreal\CesiumForUnreal.uplugin" goto done
if exist "Plugins\CesiumForUnreal" (
  echo Incomplete Cesium plugin directory. Inspect it before retrying.
  goto failed
)
set "CESIUM_FILE=%TEMP%\CesiumForUnreal-55-v2.27.0.zip"
set "CESIUM_SHA=e9dfb1fe21fdc43824459c8ee7c8524eaafc783d8dc732294b53f0b4d862edb4"
if not exist "%CESIUM_FILE%" (
  echo Fetching Cesium for Unreal 2.27.0 for UE 5.5 - about 1.45 GB...
  curl.exe -fL --output "%CESIUM_FILE%.part" "https://github.com/CesiumGS/cesium-unreal/releases/download/v2.27.0/CesiumForUnreal-55-v2.27.0.zip" || goto failed
  move /Y "%CESIUM_FILE%.part" "%CESIUM_FILE%" >nul || goto failed
)
powershell.exe -NoProfile -NonInteractive -Command "$ErrorActionPreference='Stop'; if ((Get-FileHash -LiteralPath $env:CESIUM_FILE -Algorithm SHA256).Hash -ne $env:CESIUM_SHA) { throw 'Cesium archive checksum mismatch. Inspect the file in TEMP.' }" || goto failed
if not exist "Plugins" mkdir "Plugins"
rem Retain shared plugin content, all Windows binaries, symbols, native libraries and notices.
rem Other platforms can use the full verified release in a separate project tree.
tar.exe -xf "%CESIUM_FILE%" -C "Plugins" ^
  --exclude="CesiumForUnreal/Binaries/Linux/*" ^
  --exclude="CesiumForUnreal/Binaries/Mac/*" ^
  --exclude="CesiumForUnreal/Intermediate/Build/Mac/*" ^
  --exclude="CesiumForUnreal/Intermediate/Build/Android/*" ^
  --exclude="CesiumForUnreal/Intermediate/Build/Linux/*" ^
  --exclude="CesiumForUnreal/Intermediate/Build/IOS/*" ^
  --exclude="CesiumForUnreal/Source/ThirdParty/lib/Android-aarch64-Release/*" ^
  --exclude="CesiumForUnreal/Source/ThirdParty/lib/Darwin-universal-Release/*" ^
  --exclude="CesiumForUnreal/Source/ThirdParty/lib/Linux-x86_64-Release/*" ^
  --exclude="CesiumForUnreal/Source/ThirdParty/lib/iOS-arm64-Release/*" || goto failed
if not exist "Plugins\CesiumForUnreal\Binaries\Win64\UnrealEditor-CesiumRuntime.dll" goto failed
:done
popd
exit /b 0
:failed
popd
exit /b 1
