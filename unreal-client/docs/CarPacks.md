# Car packs v1

Make a copy of [club_coupe.car](../Examples/club_coupe.car) in the game's `Saved/CarPacks` directory and relaunch. In the editor this is `unreal-client/Saved/CarPacks`; on Windows look under the packaged `ApexEarth/Saved` or `%LOCALAPPDATA%\ApexEarth\Saved`. The game creates this directory on first start. Select **Garage & paint → Car**. No C++ changes, DLLs or network requests are needed for a tune. Duplicate IDs, unknown keys, invalid ranges, invalid curves or incomplete files are rejected, with a reason in the game log. Files are read in name order.

## Format

One UTF-8 file of at most 32 KiB per car, `key=value`, decimal point, no inline comments. Lines beginning with `;` are comments. Required fields: `version=1`, `id` (1–48 lowercase ASCII letters, digits or `_`), `name` (up to 80 UTF-8 bytes), `base` (`mini_r58_jcw`, `porsche_959`, `bmw_2002_turbo` or `sentra_ser_1993`). Use a distinct id for every car. No mod-to-mod inheritance. All omitted values inherit the base; change the id if you want a fresh saved setup.

| Optional keys | Meaning |
|---|---|
| `colors` | 1–32 comma-separated sRGB `#RRGGBB` colors. The first is used on first launch. The live RGB mixer also allows arbitrary colors. |
| `drive`, `awdFrontTorqueSplit` | `FWD`, `RWD` or `AWD`; AWD requires a split strictly between 0 and 1. |
| `aspiration`, `cylinders`, `enginePosition` | `NA` or `TURBO`; 1–16 cylinders and `front` or `rear` select synthesis rate and engine-bay placement. These are four-stroke combustion cars, not EV or rotary simulations. |
| `idleRpm`, `redlineRpm`, `revLimiterRpm`, `torqueNm` | Idle below redline, limiter at or above redline. 2–64 increasing `rpm:Nm` pairs separated by commas. |
| `gears`, `finalDrive`, `shiftTimeS` | 2–10 decreasing forward ratios, final drive ratio, seconds per shift. |
| `dryMassKg`, `inertiaPitch`, `inertiaYaw`, `inertiaRoll` | Mass excluding fuel, inertia diagonal in kg·m². |
| `lengthM`, `widthM`, `heightM`, `cgHeightM`, `frontAxleDistM`, `rearAxleDistM`, `frontTrackM`, `rearTrackM`, `frontWheelRadiusM`, `rearWheelRadiusM` | Metres. Axle distances are measured from the centre of gravity. Wheelbase is their sum. |
| `frontSpringNPerM`, `rearSpringNPerM`, `brakeBiasFront`, `steeringLockDeg`, `maxBrakeTorqueFrontNm`, `maxBrakeTorqueRearNm` | Per-wheel rates, front fraction, total steering rotation and per-wheel brake limits. |
| `frontLatGrip`, `rearLatGrip`, `frontLongGrip`, `rearLongGrip`, `dragCoeffBase`, `frontalAreaM2` | Peak friction, drag coefficient and frontal area. |

See [ApexCarPack.cpp](../Source/ApexEarthCore/Private/ApexCarPack.cpp) for exact bounds. Bounds catch malformed values, not physically impossible combinations. Validate stops, weight transfer, gearing and stability on a known route.

## Moving beyond the base shell

A data pack alone reuses the base's body family. For the supported [CC0 catalog](CarCatalog.md), run [Add-Car.cmd](../Add-Car.cmd) after the first launch with the game closed. The converter writes an optional, bounded v1 or v2 (`APXCAR01` / `APXCAR02`) `<id>.mesh` file next to the `<id>.car` setup. For your own licensed local `.glb` models (up to 400k triangles), use [Import-Car.cmd](../Import-Car.cmd) — see [RealCars.md](RealCars.md). It carries body geometry and livery, not executable code. Keep these files together. The game prefers a cooked exterior when present, then the compatible sidecar, then the base shell. For other unique art, import your licensed meshes and sound waves in Unreal under `/Game/Cars/<id>/` and cook them with the project. See [model pivots, materials and gauges](Models.md) and [recording names and mixing](Audio.md). Loose FBX/GLB/WAV files are **not** runtime plugins. Retain provenance and redistribution permission for every contributed file.
