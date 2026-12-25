# Apex Earth

Real-world road racing simulator built on OpenStreetMap, AWS Terrarium elevation, and ambientCG CC0 PBR scans — supporting both:

1. **Assetto Corsa (PC, Steam)** — one-way export of any compiled road (0.25–120 km) into a standalone static `KN5 v5` single-car Practice track ZIP (no Unreal Engine or `ksEditor` required), with native `ksPerPixelNM`, `ksMultilayer_fresnel_nm`, `ksTree`, optional **EOX Sentinel-2 cloudless 2016** (CC BY 4.0) satellite ground color (`--aerial`), and optional Custom Shaders Patch (`extension/ext_config.ini`). See [`unreal-client/docs/DriveAC.md`](unreal-client/docs/DriveAC.md).
2. **Unreal Engine 5.5 (Windows x64)** — C++20 desktop prototype with a dedicated 1,000 Hz physics thread, optional live **Google Photorealistic 3D Tiles** via **Cesium ion** (`Launch-With-3DTiles.cmd`), and a local licensed `.glb` car importer (`Import-Car.cmd`). See [`unreal-client/README.md`](unreal-client/README.md) and [`unreal-client/docs/Google3DTiles.md`](unreal-client/docs/Google3DTiles.md).

## Quick start (Windows)

- **Drive in Assetto Corsa:** install [uv](https://docs.astral.sh/uv/getting-started/installation/) and double-click `unreal-client/Drive-AC.cmd` (or grab ready-to-drop `-HD.zip` tracks from the repository's **Releases** page and drag them into Content Manager).
- **Build native UE 5.5:** install Unreal Engine 5.5 + Visual Studio 2022 (`Game development with C++`) and double-click `unreal-client/Build-Windows.cmd` (downloads and verifies Cesium for Unreal 2.27.0).

## Repository layout

- `unreal-client/` — UE 5.5 project, C++20 core, Windows `.cmd` launchers, CC0 4K asphalt/2K concrete + `Env` scans (`Art/Surfaces/`), docs, and unit tests.
- `track-compiler/` — Python 3.13 route/terrain compiler, FastAPI service, Assetto Corsa `.kn5` exporter, tests, and the 7 precompiled starter stages (`compiled/`).

## Notes & attributions

- No engine binaries, Cesium plugin (~1.45 GB), Kunos Assetto Corsa assets, Google imagery/API keys, or access tokens are stored in this repository.
- Road & scenery data: © OpenStreetMap contributors (ODbL 1.0); elevation: AWS Terrain Tiles (Terrarium); surface scans: ambientCG (CC0 1.0); optional `--aerial` tiles: EOX Sentinel-2 cloudless 2016 (CC BY 4.0).
