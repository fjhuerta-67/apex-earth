# Import your own licensed car into Apex Earth

Use [Import-Car.cmd](../Import-Car.cmd) (backed by [import_car.py](../scripts/import_car.py)) to bring a **local `.glb` car model** that you created or have explicit permission to use into Apex Earth's Unreal Engine 5.5 garage.

**What it does and does not do:**
- Converts a static, uncompressed binary glTF 2.0 body shell into `<id>.mesh` (`APXCAR02`, up to 400k triangles and a 2048 px atlas).
- Writes an editable `<id>.car` v1 setup inheriting physics, audio, animated wheels and the cockpit from your chosen base car (`mini_r58_jcw`, `porsche_959`, `bmw_2002_turbo` or `sentra_ser_1993`), or cloned from an existing matching `.car` tune via `--tune`.
- Writes `<id>.provenance.json` recording your credit, license, source reference and SHA-256 hashes.
- **No automatic downloads and no game rips.** Do not import models extracted from Assetto Corsa, Forza, Gran Turismo or other games without written permission from the rights holders. A stock 3D marketplace license alone does not clear manufacturer trademarks for commercial distribution.

## Interactive Windows setup

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Build and launch Apex Earth once, then close it so `Saved\CarPacks\` exists.
3. Double-click [Import-Car.cmd](../Import-Car.cmd) inside `unreal-client`. On first run, `uv` installs Python 3.13 and the `track-compiler` support libraries (`numpy`, `pillow`). Your car files stay strictly local.
4. Enter the local path to your `.glb` (or press `S` to print offline reference links), pick a display name, unique ID, base car and optional `.car` tune.
5. Select your existing `Saved\CarPacks\` folder (commonly `%LOCALAPPDATA%\ApexEarth\Saved\CarPacks` for a packaged Windows build).
6. Optionally override forward axis, wheelbase, center, ground height, excluded part names or atlas size.
7. Enter required credit, license and source reference, then type `IMPORT` to confirm rights and install. Restart Apex Earth and choose **Garage & paint → Car**.

## Terminal example

```bat
Import-Car.cmd "D:\Cars\coupe.glb" ^
  --base porsche_959 --id my_coupe --name "My Coupe" ^
  --garage "%LOCALAPPDATA%\ApexEarth\Saved\CarPacks" ^
  --credit "Your Studio" --license "Original work" --source "Local project" ^
  --authorized --forward=-Z --atlas 1024
```

Run `Import-Car.cmd --sources` to display the two offline Sketchfab reference leads without importing anything.

## Verified offline reference leads (not bundled)

- **Porsche 959** by Yakpower — 154,600 triangles, Fusion 360 & Substance Painter, CC BY-SA 4.0: `https://sketchfab.com/3d-models/porsche-959-0530aa8fa4b74427a71c961a5bdd7087`
- **1991–1994 Nissan B13 Sentra SE-R PROGRESS** by ICantModel123 — unfinished 2.3k-triangle WIP, CC Attribution: `https://sketchfab.com/3d-models/1991-1994-nissan-b13-sentra-se-r-progress-dcc9c509847949fd809ec8f9f6c54557`

Always inspect authorship, current license terms (including attribution and ShareAlike), cockpit completeness and trademark rights yourself before exporting a `.glb`. If a model uses Draco compression, FBX/OBJ format, or external textures, export a static, uncompressed self-contained `.glb` from Blender first. See [AssetSources.md](AssetSources.md) for the full register and [ImportGLB.md](ImportGLB.md) for converter options.
