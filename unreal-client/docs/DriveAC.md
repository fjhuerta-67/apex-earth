# Drive Apex Earth roads in Assetto Corsa

Export any compiled Apex Earth road as a standalone, original point-to-point track ZIP for the original **Assetto Corsa (PC, Steam)** — no Unreal Engine build or `ksEditor` step is required. You keep your existing Assetto Corsa cars, physics, wheel force feedback, VR and audio inside Assetto Corsa. Apex Earth never reads, copies or modifies Assetto Corsa's cars or built-in files.

> **Not yet tested inside Assetto Corsa on Windows.** All exported `.kn5` binaries and geometry passed automated structural, normal, winding, bounds, spawn-clearance and timing-gate checks on Linux. Actual rendering, collision feel, spawn height and A-to-B timing still need a live test in your PC install.

## Quick start (Windows, no Unreal required)

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Extract the full source kit to a short local path (e.g. `C:\Apex`), keeping `unreal-client` and `track-compiler` side by side.
3. Double-click [Drive-AC.cmd](../Drive-AC.cmd) inside `unreal-client`. On first run, `uv` downloads Python 3.13 and the compiler's dependencies.
4. Pick one of the saved stages (start with **Autopista 95D Cuota · La Pera**), or enter **P** to search and compile a new A-to-B route online (0.25–120 km).
5. The tool writes a verified ZIP under `unreal-client\Saved\ACExports\`.
6. **Install one of two ways:**
   - **Content Manager:** drag the ZIP onto Content Manager and click Install.
   - **Built-in installer:** close Assetto Corsa first, paste your `assettocorsa` folder (containing `acs.exe` and `content\tracks\`), and type `INSTALL`. The helper stages into a temporary folder and refuses to overwrite an existing track.
7. Launch Assetto Corsa (or Content Manager), pick **Practice**, choose the new track and **one car** you already own, and drive.

## From inside Apex Earth (Unreal Engine 5.5)

With [start_routes.cmd](../scripts/start_routes.cmd) running, open the main menu, pick a stage in **01 Stage** (or compile one in **02 Plan a road**), and select **08 Export to Assetto Corsa**. The game saves the ZIP under `Saved\Exports\` and highlights it in Windows Explorer without touching your Assetto Corsa folder.

## Terminal usage (non-interactive)

```bat
Drive-AC.cmd --list
Drive-AC.cmd --track autopista-95d-cuota-la-pera-5f4a830d --out C:\Temp\la-pera-ac.zip
Drive-AC.cmd --track autopista-95d-cuota-la-pera-5f4a830d --aerial --out C:\Temp\la-pera-ac-aerial.zip
```

Non-interactive runs stay 100% offline by default, only create a new `.zip`, and never install or overwrite existing files. Pass `--aerial` (or answer `y` when prompted interactively) to download and cache optional **EOX Sentinel-2 cloudless 2016** (CC BY 4.0) satellite macro ground color under `track-compiler\cache\s2_2016\`.

## What is included and current limits

- **Single-player Practice only:** one pit box (`AC_PIT_0`), one hotlap start (`AC_HOTLAP_START_0`) and one start (`AC_START_0`) on the centerline behind the start gate. No AI line (`fast_lane.ai`), traffic or multiplayer grid.
- **A-to-B timing:** `AC_AB_START_L/R` at ~40 m and `AC_AB_FINISH_L/R` at `length − min(220 m, 10% of length)`, leaving run-off before the striped end-stop wall.
- **Materials and shaders:** uses native Assetto Corsa shaders (`ksPerPixel`, `ksPerPixelNM` with DirectX normal maps & gloss masks, `ksTree` alpha-tested double-sided foliage cards with spherical normals, and `ksMultilayer_fresnel_nm` 4 km smooth-blended terrain tiles) with mipmapped DXT1/DXT5 DDS textures derived from ambientCG CC0 1.0 scans (see [Surfaces.md](Surfaces.md); procedural fallbacks in Lite). Works without Custom Shaders Patch.
- **Barriers, bridges, tunnels and signage:** invisible set-back Kunos containment walls (`1WALL_*`, `visible=True, renderable=False`) pair with visible concrete bridge parapets and piers, corrugated W-beam steel guardrails on posts along curves/motorways/flagged edges, low curbs on open scenic stretches, concrete tunnel portal headwalls with overhead light strips, overhead highway gantries, place signs, km posts, curve chevrons and braking boards.
- **Optional CSP enhancement (`extension/ext_config.ini`):** ignored by stock AC; when Custom Shaders Patch is installed, enables GrassFX, `Material_Water` (sea/river), RainFX (puddles/soaking/wet paint), always-on tunnel lighting, and dusk/night street-lamp and window glow.
- **Aerial imagery policy:** offline exports contain no satellite tiles. Opt-in `--aerial` uses only **EOX Sentinel-2 cloudless 2016** (`https://s2maps.eu`, CC BY 4.0, attribution included in `Apex-Earth.txt`). Google Maps, Google Earth and Street View imagery are never scraped or embedded into `.kn5` tracks; for live Google Photorealistic 3D Tiles, use the UE 5.5 build with [Google3DTiles.md](Google3DTiles.md).
- **Scenery:** approximate OpenStreetMap buildings (8 facade/roof materials, window bands and parapets), trees, water, cross-roads, lights, signs and landmarks are non-colliding visuals only.
- **Monaco Harbour stage:** the compiled route retraces pavement and has an abrupt 180° reversal near 3.78 km. It gets a paved turning apron and enclosing wall, not a closed Grand Prix circuit.
