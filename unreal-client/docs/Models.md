# Vehicle geometry and licensed replacements

The playable cars ship as original, programmatically generated approximations. They are **not** manufacturer CAD, scans, licensed replicas or imported game models. Paint and dimensions come from the vehicle configuration. No vehicle download is required. To substitute more detailed geometry, import art you own or have permission to use and distribute. Keep its source, license and attribution with your project.

## Catalog cars without cooking

A [catalog install](CarCatalog.md) pairs a flat `Saved/CarPacks/<id>.car` tune with `Saved/CarPacks/<id>.mesh`. The opt-in catalog tool verifies the selected source and converts it locally. Restart the game after installing. When a car pack is selected, appearance priority is:

1. An authored `/Game/Cars/<id>/Exterior` Static Mesh, if cooked.
2. A valid sibling `.mesh` file named by the **manifest ID** (not the base preset).
3. A generated body using the tune's `base` family. A missing or invalid sidecar never changes the driving setup.

The converter targets [Kayque Rotondo's CC0 rally pack](https://github.com/kayquer/rally-cars-low-poly-3d-models/tree/70d382085dd75faba353426650068d952a760d0a). It imports the actual exterior triangles including closed doors, hood, tailgate, glass and lamp geometry. Wheel pivots define the midpoint between axles and a uniform scale matching the tune's wheelbase. The body uses the embedded 256×256 livery through `M_Catalog` (`Livery` texture times `Tint`); white paint preserves the original. Generate and cook that shared material once for the client, **not** for each car. A missing material falls back to ordinary paint. Trim, plates and lights use simulator materials rather than additional atlases.

These are stylized fictional vehicles. They use the simulator's animated wheels, steering and instrumented interior, unless replaced individually by authored meshes. In cockpit view the base preset's shell replaces the external body so unusual roofs or opaque panels cannot obstruct the driver. A different base can change the proportions or wheel-arch fit. This is not a general GLB importer: external files, arbitrary transforms, compressed geometry, skeletal animation, interlaced PNGs and other texture dimensions are unsupported.

`APXCAR01` is a little-endian, data-only format. After the 8-byte magic and two 32-bit counts it stores up to 16,384 vertices (finish ID and eight floats for position, normal and UV), up to 24,576 16-bit indices and exactly 262,144 BGRA bytes. The converter limits and decodes PNG data before publishing. On selection the runtime independently validates size, version, bounds, normals, attribute ranges, indices and triangle material consistency before creating any catalog components. The sidecar contains no resource URLs, code, object names or compressed payloads.

## Install an optional model

1. In UE 5.5 import each moving part separately as a **Static Mesh**, in centimetres. Bake transforms into the geometry and preserve the pivots below; do not merge wheels or steering into a stationary mesh. The coordinate frame is **+X forward, +Y right, +Z up**. Disable collision generation. Vehicle contact comes entirely from the simulator.
2. Use `/Game/Cars/<id>/` in the Content Browser. For example, the MINI body is `/Game/Cars/mini_r58_jcw/Exterior.Exterior`. Use the exact asset names below without an `SM_` prefix. Each piece falls back independently, so a `Wheel` alone works. `visualId` selects the procedural shape family for a mod; the folder is always its actual `id`. Use the car pack ID: 1–48 lowercase ASCII letters, digits or underscores. Unrecognized families use the notchback layout.
3. Assign your materials and optional sockets. Save the assets and select the vehicle again; loading happens synchronously when constructing the car, never on a simulation step. Check both exterior and cockpit before cooking. Include `/Game/Cars` and `/Game/Materials` in **Project Settings → Packaging → Additional Asset Directories to Cook** because assets are loaded by path. Copying FBX or GLB files into a packaged game's directory will not work.

| Asset | Pivot and contents |
|---|---|
| `Exterior` | Origin at the vehicle centre of gravity. Include the shell, windows, mirrors, lighting and any fixed spoiler. Do not include wheels. Use transparent glass or one-sided glass with outward normals so the driver can see through it. The generated moving MINI spoiler belongs to the procedural exterior only. |
| `Interior` | Same centre-of-gravity pivot as `Exterior`. Seats, trim, console, pedal box and dashboard, **without** the steering wheel. Contains the optional sockets below. |
| `Wheel` | One right wheel including tire, hub and rim, pivot at the axle centre, outward face toward +Y. Left instances are yawed 180° before spin. Bounds are scaled to each axle's rolling radius and the family tread width below; avoid bounds extensions and stray vertices. Do not include a fixed brake caliper. |
| `Steering` | Origin at the centre of the handwheel, axis +X, driver-facing side −X, top spoke/marker toward +Z. Supply actual size, **no baked-in column tilt**. |

### Reference points (cm)

Triples are local `(X, Y, Z)` rounded to two decimals. Negative Y is the left wheel. Hub Z here is nominal; suspension travel is read from each individual wheel during driving. On a modified spec, use the current axle distances, tracks and rolling radii rather than this stock table.

| `id` | Front hub | Rear hub | Driver eye | Steering pivot | Tire width F/R |
|---|---|---|---|---|---|
| `mini_r58_jcw` | 96.20, ±72.65, −17.20 | −150.50, ±73.05, −17.20 | −59.15, −37.03, 60 | −14.15, −37.03, 34 | 20.5 / 20.5 |
| `porsche_959` | 131.80, ±75.20, −11.80 | −95.40, ±77.45, −12 | −7.80, −40.48, 56 | 37.20, −40.48, 30 | 23.5 / 25.5 |
| `bmw_2002_turbo` | 117.50, ±68.75, −24.50 | −132.50, ±68.10, −24.50 | −39.50, −35.86, 58 | 5.50, −35.86, 32 | 18.5 / 18.5 |
| `sentra_ser_1993` | 92.40, ±71.75, −22.10 | −150.70, ±70.50, −22.10 | −58.15, −36.72, 58 | −13.15, −36.72, 32 | 18.5 / 18.5 |

### Optional static mesh sockets on `Interior`

- `DriverEye`: location only. Without this, the camera uses the table above.
- `SteeringHub`: location and rotation. Default is the table pivot with +12° about local +Y (column slopes down toward the front). Use unit scale.
- `TachNeedle` and `SpeedNeedle`: place at each pivot, just in front of the dial face. Orient local −X toward the driver and +Z toward the twelve-o'clock mark. Scale Z is the dial radius divided by 6 cm. The pointer sweeps 254° clockwise, from 127° left of the top to 127° right. Speedometer full scale is 340 km/h for the fastback, 240 for the classic and 260 otherwise. Tachometer full scale is the rev limiter rounded up to the next 1,000 rpm, minimum 8,000 rpm. Without these sockets an imported instrument panel is static; use the driving HUD for readouts.

### Optional material slots and night driving

Use these **slot names**, not necessarily these material names. Existing materials and textures remain in place; other slots are untouched. If a slot or parameter is absent that effect stays static. For the lighting slots, multiply the lamp's emissive color by a scalar `Glow`. Mask the emissive region to the bulb, lens or instrument markings rather than lighting a whole panel.

| Mesh | Slot | Parameter | Day → night |
|---|---|---|---|
| `Exterior` | `Paint` | Vector `Tint` | Current paint selection |
| `Exterior` | `Headlights` | Scalar `Glow` | 0.04 → 1.15 |
| `Exterior` | `TailLights` | Scalar `Glow` | 0.04 → 1.2 |
| `Exterior` | `BrakeLights` | Scalar `Glow` | 0.06 → 0.4 at rest; 7 when braking |
| `Interior` | `GaugeLights` | Scalar `Glow` | 0.18 → 1.05 |

`SetLighting` accepts darkness from 0 (daylight) to 1 (night). Procedural headlights use separate reflector and small projector surfaces, and the rear lenses separate running and brake lights. The gauge backlight and pointer channels are independent of the headlamps. The procedural materials are `M_Paint`, `M_Solid`, `M_Steel`, `M_Lamp` and `M_Glass` in `/Game/Materials`; generate them before packaging. These are emissive surfaces, not a roadway light source. No screen-space flare or extra camera is required.

### Scope and verification

The generated cabin includes moving speed and RPM needles. The fastback's five dials show fuel, average brake temperature, RPM, speed and throttle from left to right. The classic adds fuel and the notchback adds fuel and brake temperature. These are simulator instruments, not reproductions of factory clusters. Mirror faces are metallic inserts, not live camera feeds. This loader does not process skeletal rigs, model-specific animations, damage or runtime mesh downloads.

For an import, verify the four ground contacts, left/right wheel faces, steering at both locks, dash visibility, dial direction and clearance through the full suspension stroke. Check the paint picker and stop lamps in a packaged build as well as the editor. In daylight and darkness, test the rear running lights with the brake released and applied. Pause, switch between cockpit and exterior, and verify the windshield clears in cockpit mode and returns outside. The visual update tracks individual poses rather than simulation time alone, so camera, brake and light changes can still be submitted while the vehicle is frozen. If a piece reverts to generated geometry, first check the cooked folder, case-sensitive package and asset names, and Static Mesh asset type.
