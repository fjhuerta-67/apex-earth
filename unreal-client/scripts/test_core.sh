#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
out=${APEX_TEST_DIR:-$PWD/build}
mkdir -p "$out"
flags=(-std=c++20 -pthread -O3 -fno-exceptions -Wall -Wextra -Wpedantic -Werror -D_GLIBCXX_ASSERTIONS -ISource/ApexEarthCore/Public)
cxx=${CXX:-g++}
for unit in ApexCarPack ApexVehicleSim RmTrackLoader; do
  "$cxx" "${flags[@]}" -c "Source/ApexEarthCore/Private/$unit.cpp" -o "$out/$unit.o"
done
for suite in test_apex_core test_tracks test_mesh_chunks test_car_packs test_car_mesh test_session test_thread audio_model; do
  "$cxx" "${flags[@]}" "tests/$suite.cpp" "$out"/{ApexCarPack,ApexVehicleSim,RmTrackLoader}.o -o "$out/$suite"
  "$out/$suite"
done
