# Apex Earth · editor assets

The Full, Compact, Balanced and Small kits each include six surface JPEGs. The editor imports them and builds native material graphs before cooking. Lite and Starter intentionally omit the scans and generate procedural substitutes. No material downloads, marketplace content, Blueprint or Python runtime are needed during a drive.

## Prepare before cooking

Build the project's **Editor** target for UE 5.5, enable **Python Editor Script Plugin** (`PythonScriptPlugin`) and **Editor Scripting Utilities** (`EditorScriptingUtilities`), and close any open copy of the project. In Windows `cmd.exe`, from the directory containing `ApexEarth.uproject`, with `UE_ROOT` pointing to the engine installation (e.g. `C:\Program Files\Epic Games\UE_5.5`):

```bat
"%UE_ROOT%\Engine\Binaries\Win64\UnrealEditor-Cmd.exe" "%CD%\ApexEarth.uproject" -run=pythonscript -script="%CD%\scripts\prepare_editor.py" -unattended -nullrhi -nopause -nosound
if errorlevel 1 exit /b 1
```

[prepare_editor.py](../scripts/prepare_editor.py) uses Unreal's embedded Python, not a system interpreter. The expected log ends with `Apex Earth: startup map and eleven runtime materials ready.` The new `/Game/Maps/ApexEarthMain` is intentionally empty: C++ provides the scene and lighting at runtime. Existing maps are kept. The generator marks its own assets, skips matching revisions and refuses to overwrite an unmarked asset. Make separate copies before hand-editing generated materials; changing the generator can rebuild its graphs.

Include `/Game/Maps/ApexEarthMain` and the entire `/Game/Materials` directory when cooking. Runtime object-path loads are not guaranteed to be discovered by following references from an empty level. The six imported textures live in `/Game/Materials/Surfaces`. A headless `-nullrhi` run creates assets; it does **not** verify platform shader compilation or rendered appearance. After cooking, check for material compilation warnings and fallback checkerboards. Drive the same stretch dry and wet. At a low camera angle the wet road should show broken reflections rather than a continuous mirror; lines and curbs should also respond. Look for fading, not sparkling, in the distant aggregate and in the car paint as the camera pulls away.

## Sources and rights

Created using **Asphalt 020 L** and **Concrete 045** from ambientCG.com, licensed under [Creative Commons CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/). [ambientCG's license](https://docs.ambientcg.com/license/) explicitly permits redistribution of the raw assets in a game, including commercial use. The **Full** source uses the following original JPEG channels, renamed without re-encoding:

| Scan and original archive | Resolution per map | Scanned area | Project filenames in [Art/Surfaces](../Art/Surfaces/) |
| --- | ---: | ---: | --- |
| [Asphalt020L](https://ambientcg.com/a/Asphalt020L) · [4K-JPG](https://ambientcg.com/get?file=Asphalt020L_4K-JPG.zip) | 4096 × 4096 | 4.6 × 4.6 m | `T_Asphalt_{Color,NormalDX,Roughness}.jpg` |
| [Concrete045](https://ambientcg.com/a/Concrete045) · [2K-JPG](https://ambientcg.com/get?file=Concrete045_2K-JPG.zip) | 2048 × 2048 | 2 × 2 m | `T_Concrete_{Color,NormalDX,Roughness}.jpg` |

The [source metadata](https://ambientcg.com/api/v2/full_json?id=Asphalt020L,Concrete045&include=downloadData) identifies both as photogrammetry. The six Full masters total **85,065,182 bytes**. Color uses sRGB. Roughness is a linear single-channel mask read from red. Tangent-space DirectX normals use normal-map compression with no green-channel flip. The primary road and concrete samples use UV0.

### Environment texture pack for Assetto Corsa exports

The **Full, Compact 4K, Balanced and Small** kits also include a curated **3.00 MB** set of nine resized [ambientCG](https://ambientcg.com/) CC0 1.0 PBR scans under [Art/Surfaces/Env](../Art/Surfaces/Env/) (with source URLs and SHA-256 digests in `credits.json`), used by the Assetto Corsa `.kn5` exporter for multi-layer terrain detail and textured facades/roofs/bark (**Lite** omits them and falls back to deterministic procedural tiles):

| Role | ambientCG asset | Size | Files (`Color`, `NormalDX`, `Roughness`) |
| --- | --- | ---: | --- |
| Grass | [Grass004](https://ambientcg.com/a/Grass004) | 512² | `T_Grass_*.jpg` |
| Forest floor | [Ground068](https://ambientcg.com/a/Ground068) | 512² | `T_Forest_*.jpg` |
| Rock / cliff | [Rock051](https://ambientcg.com/a/Rock051) | 512² | `T_Rock_*.jpg` |
| Gravel / verge | [Gravel021](https://ambientcg.com/a/Gravel021) | 512² | `T_Gravel_*.jpg` |
| Stucco / plaster | [Plaster003](https://ambientcg.com/a/Plaster003) | 512² | `T_Plaster_*.jpg` |
| Stone | [Bricks076A](https://ambientcg.com/a/Bricks076A) | 512² | `T_Stone_*.jpg` |
| Brick | [Bricks097](https://ambientcg.com/a/Bricks097) | 512² | `T_Brick_*.jpg` |
| Roof tile | [RoofingTiles012A](https://ambientcg.com/a/RoofingTiles012A) | 512² | `T_Roof_*.jpg` |
| Tree bark | [Bark014](https://ambientcg.com/a/Bark014) | 256² | `T_Bark_*.jpg` |

### Kit profiles, verification and recovery

**Full, Compact 4K, Balanced, Small and Lite** each have their own manifest. The scan editions use six stable names; bytes, compression and dimensions can vary. Lite has an empty scan manifest. Verify with the manifest and checker supplied with that kit, not a digest from a different tier. In particular, Compact 4K is not byte-identical to the Full masters.

Run `py -3 scripts\fetch_surfaces.py --check` from the project directory for offline verification (`python3 scripts/fetch_surfaces.py --check` on other platforms). The [Full restore tool](../scripts/fetch_surfaces.py) can also restore missing originals without `--check` (about 164 MB of archives if both are absent). For a derived kit, recover missing files from the **same** kit. Never mix tiers within a scan.

[prepare_editor.py](../scripts/prepare_editor.py) never downloads content. An incomplete scan produces a procedural fallback with a warning. After restoring a file or switching kits, run preparation again before cooking. It checks the SHA-256 of each source image, reimports changed files and rebuilds the graphs that use them, including graphs that depend on the resolution of the color map. Re-cook to update the playable build.

## Runtime material contract

All eleven materials are in `/Game/Materials`, with instanced-static-mesh usage enabled for HISM. `Tint` is a linear RGB vector, not an 8-bit sRGB value. Set scalar `Wetness` on **each** asphalt, lane paint and curb instance; 0 = dry (default), 1 = wet. Values are clamped. These parameters affect appearance, not grip.

| Material | Inputs and behavior |
| --- | --- |
| `M_Asphalt` | `Tint` × scan. UV0 = signed lateral metres and route distance divided by 4. `Wetness` darkens the surface, lowers roughness and softens the aggregate. Micro-normals fade from 8 to 55 m of view depth. |
| `M_RoadPaint` | `Tint` for white/yellow lines. Grain and patchy `Wetness` stay aligned with the road in world space. |
| `M_Concrete` | Formed concrete scan × `Tint` (white by default). For scan scale, assign one UV tile per 2 m. |
| `M_Terrain` | Preserves vertex RGB, blending in exposed stone on steep slopes. Near-field relief fades from 4 to 37 m. |
| `M_Curb` | `Tint` × red/white stripes, wet response via `Wetness`. U across width, V along the track, one pair per metre. |
| `M_Steel` | Metallic finish with `Tint`. |
| `M_Paint` | `Tint` and a glossy metallic finish. UV-anchored flecks fade between 0.85 and 5.75 m. This is a single layer, not a true two-layer clear coat: UE 5.5's [Python material-property enum](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/MaterialProperty?application_version=5.5) does not expose the two custom-data inputs. |
| `M_Catalog` | Glossy opaque catalog body. `Livery` is an sRGB `Texture2D` sampled with the original glTF UV0 (top-left origin). RGB × linear `Tint`, alpha ignored. Engine `WhiteSquareTexture` is the neutral default if no livery is bound; no surface scans are needed. |
| `M_Solid` | Matte `Tint` for trim and scenery; no weather response. |
| `M_Lamp` | `Tint` × scalar `Glow` drives emissive color. |
| `M_Glass` | Two-sided translucent `Tint`, clearer head-on and darker at glancing angles, without a scene-color pass. |

### Surface detail and cost

The road uses one extra lookup of the asphalt color map at a coarse mip (about 64 × 64 texels), projected across 27.7 × 43.1 m in world XY. That variation breaks up the 4 m road repeat and controls the apparent water film on asphalt, paint and curbs. Broad wheel paths follow road U every 1.68 m, slightly polishing the dry surface and displacing some water. They approximate typical traffic wear, not recorded tire tracks, exact lane positions or simulated drainage.

With all scans present, the generated graphs use four texture samples for asphalt, three for concrete, two each for road paint, curbs and terrain, one each for car paint and catalog liveries, and none for the remaining finishes. These are graph counts, not GPU timings. No procedural noise nodes are used in the scanned graphs. Run `python3 tests/test_editor_materials.py` for [offline graph and cache tests](../tests/test_editor_materials.py); the test doubles do not compile HLSL.

UE 5.5 reference: [command-line scripting](https://dev.epicgames.com/documentation/en-us/unreal-engine/scripting-the-unreal-editor-using-python?application_version=5.5), [map operations](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/EditorLoadingAndSavingUtils?application_version=5.5), [texture import](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/AssetImportTask?application_version=5.5), [material editing](https://dev.epicgames.com/documentation/en-us/unreal-engine/python-api/class/MaterialEditingLibrary?application_version=5.5).
