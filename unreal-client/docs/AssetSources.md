# Apex Earth | Vehicle sourcing register

**20 Dec 2026 · Four featured vehicles.** No commercial vehicle assets were purchased, downloaded, auditioned or cleared. No listing verified a complete, production-ready cockpit, exterior and matching engine, exhaust and cabin recordings for any of the four presets. Prices are USD snapshots, not quotes. The links below are leads, not runtime dependencies.

## Repositories: automated vs manual

- **Local GLB importer:** [Import-Car.cmd](../Import-Car.cmd) converts static, uncompressed local `.glb` shells you created or have permission to use (up to 400k triangles, `APXCAR02`) with a saved `.provenance.json` record. See [RealCars.md](RealCars.md) and [ImportGLB.md](ImportGLB.md).
- **Connected:** [Kayque Rotondo’s original CC0 catalog](CarCatalog.md). The external installer indexes 89 fictional cars. The Bombom sample was converted and checked offline. It does not replace the four featured cars.
- **High-detail reference, manual only:** [Khronos Car Concept](https://github.com/KhronosGroup/glTF-Sample-Assets/tree/main/Models/CarConcept) demonstrates clearcoat, transmission and paint variants. Model and textures: Eric Chadwick for Darmstadt Graphics Group GmbH, © 2024, CC BY 4.0. The Khronos and 3D Commerce logos have separate terms. Check the legal section, preserve attribution, credit edits and clear or remove the logos before redistribution. This is not an OEM model or a supported catalog download. It would need setup, pivots, materials and cockpit work through the [Unreal art pipeline](Models.md).

## Body and cockpit

| Preset | Evidence and acquisition decision |
| --- | --- |
| 2013 MINI John Cooper Works Coupé · `mini_r58_jcw` | **Commission.** No verified original licensed R58 mesh. Require the two-seat fixed roof, JCW trim, active spoiler and [2013 Coupé specifications](https://www.auto123.com/en/new-cars/technical-specs/mini/john-cooper-works/2013/coupe/base/), not a hatch or roadster. Exclude game conversions. |
| 1987 Porsche 959 · `porsche_959` | **Screen.** [valvetin’s 1987 959](https://sketchfab.com/3d-models/1987-porsche-959-678ed0b096bd4b99839888eef6075666) lists CC Attribution, 313.9k triangles, moving wheels, doors and trunk. No demonstrated driver-view quality or authorship chain. Verify stock road trim and request cockpit renders before considering use. |
| 1974 BMW 2002 Turbo · `bmw_2002_turbo` | **Hold.** [desmonster, 3DExport #99180](https://3dexport.com/3d-model-bmw-2002-turbo-99180) lists USD 69.30 (regular 99), 54,985 polygons, unrigged, no confirmed cockpit. Its “1972” date predates [BMW production](https://www.bmwgroup-classic.com/en/models/bmw-classics/product-description-page.ad-45-1.bmw-2002-turbo.html). Basic lists one game up to 250,000 downloads/sales; verify Extended for larger distribution. |
| 1993 Nissan Sentra SE-R · `sentra_ser_1993` | **Commission.** [ICantModel123’s B13](https://sketchfab.com/3d-models/1991-1994-nissan-b13-sentra-se-r-progress-dcc9c509847949fd809ec8f9f6c54557) is a free CC Attribution work in progress, 2.3k triangles, not a finished cockpit. Require the two-door body, [1993 front spoiler and revised interior](https://www.se-r.net/about/sentra_se-r/history.html). |

Additional **unverified** leads: CGTrader’s [Porsche 959 Rigged](https://www.cgtrader.com/3d-models/car/sport-car/porsche-959-rigged) and [BMWW 2002 Turbo Rigged](https://www.cgtrader.com/3d-models/car/sport-car/bmww-2002-turbo-rigged) advertise detailed cabins in search results. Direct verification was blocked; price, rights and provenance unknown. Reject editorial-only, noncommercial or game-derived material for commercial release. A marketplace license alone does not clear manufacturer branding or vehicle designs.

## Real recordings

| Vehicle | Verified coverage and missing material |
| --- | --- |
| MINI | [Pole Position Cooper S](https://pole.se/product/mini-cooper-s/) · 119, [single user](https://pole.se/shop/eula/). Eight channels including engine, exhaust, intake and cabin; 1.6 turbo but **not confirmed R58 JCW**. [Flysound JCW](https://www.asoundeffect.com/sound-library/mini-john-cooper-works/) · 179, quad interior; its [track list](https://www.asoundeffect.com/wp-content/uploads/2021/05/MJCW-2705-3.0-short.pdf) specifies **2017 2.0**, not 2013. |
| Porsche | [Rock The Speakerbox CORE – Cars](https://www.asoundeffect.com/sound-library/rtsbc-cars/) · 59, 24-bit/48 kHz. [Cues 26–28](https://www.asoundeffect.com/wp-content/uploads/2026/01/RTSB_Core_Base_032_Cars_Datasheet.pdf) are **959 interior** high-RPM first gear, acceleration and deceleration. No confirmed model year, isolated engine/exhaust or steady load loops. |
| BMW | [Sound Portugal BMW Tilux 2000](https://www.asoundeffect.com/sound-library/bmw-tilux-2000/) · 90, 24-bit/96 kHz engine, stereo cabin and exhaust. Different car; not a 2002 Turbo recording. |
| Nissan | [Open Car Sound Library – Sentra](https://opencarsounds.com/cars/nissan-sentra/) · three free 8-second CC BY 3.0 rev/pass clips, including modified exhaust. No confirmed stock 1993 SR20DE or cabin tracks. |

[A Sound Effect’s license](https://www.asoundeffect.com/license-agreement/) covers synchronized game use per licensed user, not standalone sound distribution. Confirm permitted edits and seat counts before purchase. For exact replacements, request quotes from [EMS3D](https://ems3d.com/3d-scanning-for-gaming-and-simulation/) for exterior/cockpit scans plus separately scoped game art, and [Pole Position](https://pole.se/field-recording/) for vehicle sourcing and on-location audio. Vehicle availability is unconfirmed.

## Before ingest

1. **Rights:** Verify original authorship and commercial interactive, modification and distribution rights. Archive dated terms, invoice, permissions and required credits (creator, source, license and edits) privately. Keep restricted sources out of shared repositories.
2. **Meshes:** Check measured scale in cm, wheelbase, pivots, LODs, PBR and dash readability at driver eye height. Import separate `Exterior`, `Interior`, `Steering` and `Wheel` static meshes under `/Game/Cars/<preset-id>`. Verify `Paint` and `BrakeLights` slots and `DriverEye`, `SteeringHub`, `TachNeedle`, `SpeedNeedle` interior sockets.
3. **Audio:** Request synchronized engine, exhaust and cabin masters with RPM/load logs. Prepare 16 seamless mono looping Sound Waves in the car’s `Audio` folder: `{Engine,Exhaust}_{Load,Coast}_{1000,2000,4000,6000}`. Preserve stereo cabin recordings separately; they are **not** isolated engine loops or a dedicated runtime channel. Test transitions and camera perspectives in a cooked build with and without optional assets.
