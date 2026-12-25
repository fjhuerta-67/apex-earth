#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root=$PWD
project=$root/ApexEarth.uproject
case ${1:-shipping} in
  shipping) target_type=Shipping; extras=(-compressed -nodebuginfo) ;;
  development) target_type=Development; extras=() ;;
  *) echo 'Usage: build_linux.sh [shipping|development]' >&2; exit 2 ;;
esac
: "${UE_ROOT:?Set UE_ROOT to the extracted Linux UE 5.5 folder containing Engine.}"
engine=$UE_ROOT/Engine
if [[ ! -x $engine/Binaries/Linux/UnrealEditor ]]; then
  echo 'An Epic-authorized UE 5.5 Linux installation is required.' >&2
  exit 1
fi
if [[ ! -f Plugins/CesiumForUnreal/CesiumForUnreal.uplugin && ! -f $engine/Plugins/Marketplace/CesiumForUnreal/CesiumForUnreal.uplugin ]]; then
  echo 'Install Cesium for Unreal 2.27 for UE 5.5 into Plugins first. See README.' >&2
  exit 1
fi
mkdir -p Content/{Tracks,Cars}
for stage in ../track-compiler/compiled/*; do
  [[ -f $stage/meta.json && -f $stage/terrain.bin && -f $stage/spline.bin ]] || continue
  target=Content/Tracks/${stage##*/}
  mkdir -p "$target"
  cp "$stage"/{spline.bin,terrain.bin,meta.json} "$target/"
done
"$engine/Build/BatchFiles/Linux/Build.sh" ApexEarthEditor Linux Development -Project="$project" -WaitMutex
"$engine/Binaries/Linux/UnrealEditor" "$project" -run=pythonscript -script="$root/scripts/prepare_editor.py" -unattended -nop4 -nullrhi -nopause -nosound -stdout
[[ -f Content/Maps/ApexEarthMain.umap ]]
for mat in Asphalt Concrete Terrain Curb RoadPaint Steel Paint Solid Lamp Glass Catalog; do [[ -f Content/Materials/M_$mat.uasset ]]; done
"$engine/Build/BatchFiles/RunUAT.sh" BuildCookRun -project="$project" -noP4 -installed -unattended -platform=Linux -clientconfig="$target_type" "${extras[@]}" -build -cook -map=/Game/Maps/ApexEarthMain -stage -pak -iostore -archive -archivedirectory="$root/Builds/$target_type" -utf8output
