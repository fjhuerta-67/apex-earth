# Local GLB converter (`APXCAR02`)

[import_glb.py](../scripts/import_glb.py) converts a single self-contained, uncompressed binary **glTF 2.0 (`.glb`)** car model you own or have permission to convert into Apex Earth's bounded data-only runtime format (`APXCAR02`). It runs offline with the `track-compiler` Python environment (NumPy + Pillow) and makes no network requests.

For the guided Windows workflow that also writes the `.car` setup and `.provenance.json` record, see [RealCars.md](RealCars.md) and [Import-Car.cmd](../Import-Car.cmd).

## Limits and budgets

- Input file: up to **128 MiB**, single embedded `BIN` chunk, no external URIs, no data URIs, no skinning, no morph targets, no Draco/meshopt compression.
- Output mesh: up to **600,000 vertices** and **400,000 triangles** with **32-bit unsigned indices** (supporting high-detail shells past the 65,535-vertex `APXCAR01` limit).
- Texture atlas: **512**, **1024** (default) or **2048** px square, raw BGRA8 sRGB. Up to 64 textured materials; up to 32 UV repeats per material; embedded PNG/JPEG up to 8192 px/side and 64 MP total decode budget.
- Coordinate normalization: Y-up source, selectable forward axis (`+Z`, `-Z`, `+X`, `-X`), scaled into wheelbase units and checked against `|x| <= 1.5`, `|y| <= 1.0`, `-0.15 <= z <= 1.5` in [ApexCarMesh.h](../Source/ApexEarthCore/Public/ApexCarMesh.h).

## CLI

```sh
python scripts/import_glb.py INPUT.glb OUTPUT.mesh \
  --forward=+Z --atlas 1024
```

Optional overrides (in the GLB's own units):
- `--wheelbase`: distance between front and rear axles (default: inferred from wheel-named nodes, else 60% of body length).
- `--center`: axle midpoint along the chosen forward axis.
- `--ground`: source Y of the road plane.
- `--exclude`: simple case-insensitive regex (no `*`, `+`, `?`, `{}` quantifiers) replacing the default exclusion of wheels, tires, brakes, interior, steering, seats and shadow planes. Pass `--exclude=` to keep all parts.

## Material mapping and limitations

- Material names matching `headlight`/`headlamp`, `brake`/`tail`/`rearlight` and `glass`/`windscreen`/`windshield`/`window` (or blended alpha < 0.8) route to the dedicated lamp and glass slots.
- All other opaque surfaces bake into the single `M_Catalog` diffuse atlas (solid `baseColorFactor` swatches plus packed `baseColorTexture` tiles). Metallic, roughness, normal, clearcoat, iridescence and vertex color channels are not baked; use cooked Unreal assets under `/Game/Cars/<id>/` (see [Models.md](Models.md)) for full multi-map PBR and custom working cockpits.
- Existing `APXCAR01` sidecars from the CC0 catalog remain supported unchanged.
