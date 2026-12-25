# Apex Earth

Drive real-world roads anywhere on Earth (0.25–120 km), built from OpenStreetMap, AWS Terrarium elevation, and ambientCG CC0 PBR scans.

Apex Earth gives you **two ways to drive**:

1. **Full Standalone Game — Unreal Engine 5.5 (Windows x64):** C++20 desktop simulator with a dedicated 1,000 Hz physics thread, 4 starter cars, 7 precompiled real-world roads, optional live **Google Photorealistic 3D Tiles** via **Cesium ion**, an in-game A-to-B road planner, and a local `.glb` car importer.
2. **Assetto Corsa Track Exporter (PC, Steam):** One-way export of any compiled road straight into a static `KN5 v5` single-car Practice track ZIP (no Unreal Engine or `ksEditor` required), so you can drive these roads with your existing Assetto Corsa cars, physics, wheel FFB, VR, and audio.

> [!IMPORTANT]
> **Source kit — no prebuilt `ApexEarth.exe` is attached.** Because a Windows UE 5.5 executable cannot be compiled on headless Linux, the repository and release hold the complete source and assets. You run `Build-Windows.cmd` **once** on your Windows PC to compile `ApexEarth.exe`.
>
> **Verification status:** All `.kn5` binaries, release archives, Python tests, and native C++20 suites passed automated verification on Linux. Live Windows UE 5.5 compilation, HDR, ray tracing, live Cesium 3D Tiles streaming, and in-game Assetto Corsa rendering (stock and CSP + Pure) still require a test run on your Windows PC.
>
> **Realistic visual expectations:** Neither mode matches a handcrafted, laser-scanned AAA circuit like Forza or Gran Turismo. In **Assetto Corsa**, tracks look like clean, generated PBR hillclimb mods (approximate OSM buildings, crossed-card foliage, ~10 m/px Sentinel-2 ground color sharpened with CC0 detail; enhanced by CSP + Pure). In **Apex Earth (UE 5.5) with Google 3D Tiles**, major cities and coasts look like *Microsoft Flight Simulator* at street level — immediately recognizable real landmarks and buildings from mid-range, with softer/blobby aerial photogrammetry right beside the car and uneven coverage in rural mountain regions.

---

## Table of Contents

- [Which File Should I Download?](#which-file-should-i-download)
- [Included Starter Content (Works Offline)](#included-starter-content-works-offline)
- [Part A · Full Standalone Game (Unreal Engine 5.5)](#part-a--full-standalone-game-unreal-engine-55)
  - [Step 1 · Install Windows Prerequisites](#step-1--install-windows-prerequisites)
  - [Step 2 · Get the Project into `C:\Apex`](#step-2--get-the-project-into-capex)
  - [Step 3 · Build `ApexEarth.exe`](#step-3--build-apexearthexe)
  - [Step 4 · First Drive (Offline)](#step-4--first-drive-offline)
  - [Step 5 · Turn On Live Google Photorealistic 3D Tiles (Optional)](#step-5--turn-on-live-google-photorealistic-3d-tiles-optional)
  - [Step 6 · Plan and Drive Any Road in the World (Optional)](#step-6--plan-and-drive-any-road-in-the-world-optional)
  - [Step 7 · Add More Cars (Optional)](#step-7--add-more-cars-optional)
- [Part B · Controls, Menu Map & RTX 4070 Settings](#part-b--controls-menu-map--rtx-4070-settings)
- [Part C · Drive the Same Roads in Assetto Corsa](#part-c--drive-the-same-roads-in-assetto-corsa)
- [Troubleshooting](#troubleshooting)
- [Updating From GitHub](#updating-from-github)
- [Repository Layout & Documentation](#repository-layout--documentation)
- [Attributions & Licensing](#attributions--licensing)

---

## Which File Should I Download?

You do **not** need every file on the [`v1.0-hd` Release](https://github.com/fjhuerta-67/apex-earth/releases/tag/v1.0-hd) page. Pick **only** what matches your goal:

| File | Size | What it is | Download it if… |
|---|---:|---|---|
| **`ApexEarth-UE55-HD-Full.zip`** | ~99 MB | Complete game source, 7 starter stages, **4K** asphalt / **2K** concrete scans, and 9 CC0 `Env` scans | **You want the full UE 5.5 game** (and/or `Drive-AC.cmd`) and aren't using `git clone` |
| `ApexEarth-UE55-HD-4K-Compact.zip` | ~56 MB | Same code + 7 stages + `Env` scans; recompressed 4K/2K road scans | You want a smaller download while keeping 4K/2K dimensions |
| `ApexEarth-UE55-HD-Balanced.zip` | ~27 MB | Same code + 7 stages + `Env` scans; 2048²/1024² road scans | You are on a slower connection |
| `ApexEarth-UE55-HD-Lite.zip` | ~11 MB | Same code + 7 stages; **no scans** (procedural fallback surfaces) | You want the smallest possible kit for scripts only |
| `ApexEarth-AC-LaPera-HD.zip` | ~35 MB | Ready-to-drop AC track (La Pera, Sentinel-2 aerial) | You want to test **Assetto Corsa** immediately (no Unreal or `uv`) |
| `ApexEarth-AC-Stelvio-HD.zip` | ~26 MB | Ready-to-drop AC track (Stelvio Hairpins, Sentinel-2 aerial) | You want to test **Assetto Corsa** immediately |
| `ApexEarth-AC-Malibu-HD.zip` | ~27 MB | Ready-to-drop AC track (Malibu PCH, Sentinel-2 aerial) | You want to test **Assetto Corsa** immediately |
| `ApexEarth-HD-SHA256.txt` | <1 KB | SHA-256 checksums for all 7 ZIPs | You want to verify download integrity (optional) |

> **Tip:** Cloning this repository with `git clone` gives you the **exact same contents** as `ApexEarth-UE55-HD-Full.zip` — don't do both.

---

## Included Starter Content (Works Offline)

### 7 precompiled real-world stages (`track-compiler/compiled/`)

| Stage name | Length | Stage ID | Notes |
|---|---:|---|---|
| Autopista 95D Cuota · La Pera | 25.51 km | `autopista-95d-cuota-la-pera-5f4a830d` | Recommended first offline drive |
| Alt: Carretera México - Cuernavaca (Libre) | 22.15 km | `alt-carretera-m-xico-cuernavaca-libr-241cc900` | Twisty mountain alternate |
| I 5 North (54 → Disneyland) | 24.42 km | `i-5-north-54-disneyland-f397ba39` | Strong 3D Tiles coverage area |
| Monaco Harbour · Riviera | 9.10 km | `monaco-harbour-riviera-f82a0e51` | Great for 3D Tiles; has a 180° turnaround apron near 3.78 km (not a closed GP circuit) |
| Pacific Coast Highway · Malibu | 12.96 km | `pacific-coast-highway-malibu-291111e0` | Coastal corridor; strong 3D Tiles coverage |
| Stelvio Upper Hairpins | 14.16 km | `stelvio-upper-hairpins-27dbf743` | Tight alpine switchbacks |
| Stelvio West Tunnels (Bormio) | 21.22 km | `stelvio-west-tunnels-bormio-38569e94` | Mountain descent with tunnels |

### 4 starter cars

All four use original procedural exterior/cockpit geometry, custom RGB paint, and editable ABS / TC / transmission / brake bias:

- **2013 MINI John Cooper Works Coupe (R58)** (`mini_r58_jcw`)
- **1987 Porsche 959** (`porsche_959`)
- **1974 BMW 2002 Turbo** (`bmw_2002_turbo`)
- **1993 Nissan Sentra SE-R (B13)** (`sentra_ser_1993`)

*(Engine audio is synthesized, not recorded from OEM cars.)*

---

## Part A · Full Standalone Game (Unreal Engine 5.5)

### Step 1 · Install Windows Prerequisites

Do this once on your Windows 10/11 x64 PC (DirectX 12, Shader Model 6 GPU required; leave plenty of free SSD space for UE 5.5, Visual Studio, and build files):

1. **Unreal Engine 5.5**
   - Install the [Epic Games Launcher](https://www.unrealengine.com/download) and sign in.
   - Open **Unreal Engine → Library → Engine Versions (`+`)** and install **5.5.x** (specifically **5.5**, matching the Cesium 2.27.0 plugin binary).
   - Keep the default folder: `C:\Program Files\Epic Games\UE_5.5`.
2. **Visual Studio 2022**
   - Install [Visual Studio 2022 Community](https://visualstudio.microsoft.com/vs/community/) (free).
   - In the Visual Studio Installer, check the **Game development with C++** workload (keep the default **MSVC v143** build tools and **Windows 10/11 SDK** checked).
   - Reboot if the installer asks.
3. **`uv` (optional — install later if you prefer)**
   - Only required for [Step 6 (Plan new roads)](#step-6--plan-and-drive-any-road-in-the-world-optional), [Step 7 (`Import-Car.cmd`)](#step-7--add-more-cars-optional), or `Drive-AC.cmd`.
   - Install from https://docs.astral.sh/uv/getting-started/installation/ (in PowerShell: `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`), then **close and reopen** any terminal window.

---

### Step 2 · Get the Project into `C:\Apex`

Use a **short, simple folder path** like `C:\Apex` (no spaces or deep nesting — Unreal Engine's Windows cooker can fail on long file paths).

Choose **one** method:

#### Option 1 — Clone with Git (easiest to pull future updates)
1. Install [Git for Windows](https://git-scm.com/download/win).
2. Open **Command Prompt** and run:
   ```bat
   git clone https://github.com/fjhuerta-67/apex-earth.git C:\Apex
   ```
3. Sign into GitHub as `fjhuerta-67` when Git Credential Manager prompts (this is a private repo).

#### Option 2 — Download the Full ZIP (no Git required)
1. Open the [`v1.0-hd` Release](https://github.com/fjhuerta-67/apex-earth/releases/tag/v1.0-hd) and download **`ApexEarth-UE55-HD-Full.zip`**.
2. Right-click the ZIP → **Extract All…** → set the destination to **`C:\Apex`**.

#### Verify your folder layout before building
Confirm both of these exact paths exist (not nested inside an extra `ApexEarth-UE55-HD-Full\` subfolder):
- `C:\Apex\unreal-client\ApexEarth.uproject`
- `C:\Apex\track-compiler\pyproject.toml`

*(Optional offline texture check — open Command Prompt in `C:\Apex\unreal-client` and run `py -3 scripts\fetch_surfaces.py --check` to verify all 6 road scans match their SHA-256 manifest.)*

---

### Step 3 · Build `ApexEarth.exe`

Make sure **Unreal Editor** and **Live Coding** are closed before starting.

1. Open File Explorer to **`C:\Apex\unreal-client\`**.
2. Double-click **`Build-Windows.cmd`**.
   - *If you installed UE 5.5 in a custom folder instead of `C:\Program Files\Epic Games\UE_5.5`:* open **Command Prompt** in `C:\Apex\unreal-client` and run:
     ```bat
     set "UE_ROOT=D:\Your\Path\To\UE_5.5"
     scripts\build_windows.cmd
     ```
3. Wait for the build to finish (typically **30–60 minutes** on the first run). The script automatically runs:
   - **Cesium download (first run only):** fetches **Cesium for Unreal 2.27.0 for UE 5.5** (~1.45 GB) to `%TEMP%\CesiumForUnreal-55-v2.27.0.zip`, checks its SHA-256 hash (`e9dfb1fe21fdc43824459c8ee7c8524eaafc783d8dc732294b53f0b4d862edb4`), and extracts only the Windows libraries into `Plugins\CesiumForUnreal\`.
   - **Stage copy:** copies the 7 compiled stages from `..\track-compiler\compiled\` into `Content\Tracks\`.
   - **`[1/3]`** Compiles the `ApexEarthEditor` Win64 C++ modules.
   - **`[2/3]`** Runs `scripts\prepare_editor.py` headless (`-nullrhi`) to create `/Game/Maps/ApexEarthMain` and all 11 `/Game/Materials/M_*` materials from your scans.
   - **`[3/3]`** Runs `RunUAT BuildCookRun` to build, cook, and package a compressed Win64 **Shipping** build.
4. When it succeeds, it prints the package size and produces:
   ```text
   C:\Apex\unreal-client\Builds\Shipping\Windows\ApexEarth.exe
   ```

> **Moving the game:** If you copy the finished game to another drive or folder, copy the **entire `Windows\` directory**, not just `ApexEarth.exe`.
>
> **Other build targets (from Command Prompt in `C:\Apex\unreal-client`):**
> - `scripts\build_windows.cmd development` — builds a diagnostic binary with extra logging under `Builds\Development\Windows\`.
> - `scripts\build_windows.cmd editor` — prepares assets and opens the project inside the Unreal Engine 5.5 Editor.

---

### Step 4 · First Drive (Offline)

1. Double-click **`C:\Apex\unreal-client\Builds\Shipping\Windows\ApexEarth.exe`**.
   - First launch can take a little extra time while DirectX 12 compiles shaders.
   - Leave **Live Cesium scenery** **Off** for your very first test.
2. In the main menu:
   - Use **`01   Stage`** (left/right arrows) to pick **`Autopista 95D Cuota · La Pera`**.
   - Optionally open **`03   Garage & paint`** to pick one of the 4 cars and change its color/aids.
   - Select **`Load selected stage`** (or **`Drive / resume`**) and press **Enter**.
3. Hold throttle/clutch through the **3-second launch hold** — the car releases at **GO**.
4. Exit cleanly once (`Esc` → **`Quit to desktop`**) so Windows creates the `%LOCALAPPDATA%\ApexEarth\Saved\` folders (including `Saved\CarPacks\` and `Saved\Tracks\`).

---

### Step 5 · Turn On Live Google Photorealistic 3D Tiles (Optional)

Live streaming replaces the offline local terrain and OSM box buildings with real-world 3D photogrammetry streamed through **Cesium ion**, while keeping Apex Earth's smooth road surface, markings, and 1,000 Hz physics.

1. Sign in or create an account at [Cesium ion](https://ion.cesium.com/).
2. In Cesium ion's **Asset Depot**, add **Google Photorealistic 3D Tiles** to your account (subject to Cesium ion eligibility, quotas, and Google Maps Platform terms/billing).
3. Open **My Assets** and write down the numeric **Asset ID** for that tileset.
4. Open **Access Tokens → Create token**:
   - Give it a name (e.g. `ApexEarth-ReadOnly`).
   - Grant **read-only** access (`assets:read`) **scoped strictly to that single Asset ID**.
   - Copy the token. **Never** commit it to Git, paste it into chat, or save it in a shared file.
5. In File Explorer, double-click **`C:\Apex\unreal-client\Launch-With-3DTiles.cmd`** *(you can also copy this script right beside `ApexEarth.exe` if you moved the packaged folder)*.
   - Enter your numeric **Asset ID** and press **Enter**.
   - Paste your **read-only access token** and press **Enter** — the input is **hidden** (PowerShell masked prompt). Both values are kept **only** in that launched process and cleared automatically when you close the game; nothing is written to disk or echoed.
6. Inside Apex Earth:
   - Load **`Monaco Harbour · Riviera`** or **`Pacific Coast Highway · Malibu`** first (strongest 3D coverage; `I 5 North (54 → Disneyland)` is also great).
   - Press **`Esc`** → **`05   Road & atmosphere`**.
   - Confirm the status says **`Local terrain · Cesium token ready`**.
   - Select **`Live Cesium scenery`** and switch it to **`On`**.
   - The local terrain stays visible while tiles load (`Streaming XX% · local fallback`) and swaps automatically once renderable tile meshes arrive.
7. **Fine-tune while driving:**
   - **Height alignment:** press **`[`** or **`]`** to nudge the 3D Tiles up/down in **`0.5 m`** steps (or adjust **`Tile height trim`** in `05 Road & atmosphere`). Compiled stages use a flat local tangent plane while 3D Tiles use the WGS84 ellipsoid, so small adjustments are normal on long or steep routes.
   - **Sharpness vs. speed:** adjust **`Tile error · lower is sharper`** (defaults to **`8 px`**, range `4–32 px`, step `2 px`). Lower = sharper buildings/trees with more VRAM & bandwidth; raise to `12–16 px` if streaming lags.
   - **Fallback:** turn **`Live Cesium scenery`** back **`Off`** anytime if coverage is missing or looks off.

> Streaming intentionally resets to **Off** each time you launch the game, and on-screen provider credits (`ShowCreditsOnScreen`) stay enabled. No Google Maps API key is ever entered into Apex Earth. See [`unreal-client/docs/Google3DTiles.md`](unreal-client/docs/Google3DTiles.md) for full details and terms.

---

### Step 6 · Plan and Drive Any Road in the World (Optional)

Requires **`uv`** from [Step 1](#step-1--install-windows-prerequisites) and an internet connection (uses public Nominatim, Valhalla/OSRM, OpenFreeMap/VersaTiles, and AWS Terrarium endpoints).

1. Double-click **`C:\Apex\unreal-client\scripts\start_routes.cmd`**.
   - On first run, `uv` automatically downloads Python 3.13 and the compiler's dependencies.
   - **Leave this Command Prompt window open** while you play (it listens locally on `127.0.0.1:8000` only; press `Ctrl+C` when finished).
2. Launch `ApexEarth.exe` (or `Launch-With-3DTiles.cmd`).
3. Open **`02   Plan a road`**.
4. Enter a place name or `latitude, longitude` for **Find A** (start) and **Find B** (finish), choose the matching results, and click **Preview routes** (supported length: **0.25–120 km**).
5. Select the candidate route you want to compile and wait a few minutes while it fetches road geometry, elevation, and scenery.
6. The compiled stage is saved permanently under `%LOCALAPPDATA%\ApexEarth\Saved\Tracks\` — after that, it stays playable **offline** without `start_routes.cmd`.

---

### Step 7 · Add More Cars (Optional)

Make sure you have **launched and closed `ApexEarth.exe` at least once** so `%LOCALAPPDATA%\ApexEarth\Saved\CarPacks\` exists.

#### Option A — Import your own licensed `.glb` car
Requires **`uv`**. The file must be a **static, uncompressed, self-contained `.glb`** (if your model is `.fbx`, `.obj`, Draco-compressed, or uses external textures, open it in Blender and export as `.glb` with compression turned off). Supports up to 600k vertices / 400k triangles and a 512 / 1024 / 2048 px diffuse atlas (`APXCAR02`). Do **not** rip models from commercial games.

1. Double-click **`C:\Apex\unreal-client\Import-Car.cmd`**.
2. Paste the path to your local `.glb` file (or press **`S`** to view two offline Sketchfab reference leads).
3. Choose a display name, unique ID, base car (for physics, audio, animated wheels, and cockpit), and optional `.car` tune.
4. For the install folder, enter `%LOCALAPPDATA%\ApexEarth\Saved\CarPacks` (for a packaged Shipping build; use `C:\Apex\unreal-client\Saved\CarPacks` when running inside the Editor).
5. Optionally adjust forward axis, wheelbase, center, ground height, excluded part regex, or atlas size.
6. Enter the required credit, license, and source reference, then type **`IMPORT`** to confirm and install.
7. Restart Apex Earth and select it under **`03   Garage & paint` → `Car`**.

Full guide & CLI flags: [`unreal-client/docs/RealCars.md`](unreal-client/docs/RealCars.md) · [`unreal-client/docs/ImportGLB.md`](unreal-client/docs/ImportGLB.md).

#### Option B — Install from the optional 89-car CC0 retro catalog
Requires Python 3.11+ (`py` launcher) or `uv`. These are fictional low-poly CC0 shells (not OEM scans) that reuse the base cockpit and wheels.

1. Double-click **`C:\Apex\unreal-client\Add-Car.cmd`** (browsing is offline; only confirming downloads the selected car).
2. Search (e.g. `bombom`, `AWD`, or a year), pick a single car, select `%LOCALAPPDATA%\ApexEarth\Saved\CarPacks`, and confirm.
3. Restart Apex Earth and choose **`03   Garage & paint` → `Car`**.

---

## Part B · Controls, Menu Map & RTX 4070 Settings

### Controls

| Action | Keyboard | Gamepad |
|---|---|---|
| Throttle / Brake | `W` / `S` (or `Up` / `Down`) | Right / Left trigger |
| Steer | `A` / `D` (or `Left` / `Right`) | Left stick |
| Shift up / down | `E` / `Q` | Right / Left shoulder |
| Handbrake | `Space` | `B` |
| Clutch | `Left Shift` | — |
| Cycle camera (cockpit / hood / chase) | `C` | `Y` |
| Cycle weather (day / dusk / moonlight / wet) | `V` | — |
| Swap car | `Tab` | — |
| Photo mode (freeze + mouse orbit / wheel zoom) | `P` | — |
| Restart stage | `R` | — |
| Rewind (~3.5 s, up to 12 s history) | `Backspace` | `X` |
| 3D Tiles height trim (±0.5 m) | `[` / `]` | — |
| Open / close menu | `Esc` or `F10` *(use `F10` in Editor PIE)* | Menu |
| Navigate / adjust / confirm / back | Arrows / `Enter` / `Esc` *(or mouse click)* | D-pad / `A` / `B` |

*(Eight keyboard bindings can be remapped in **`04   Controls`**. Direct steering-wheel force feedback is not ported to the UE 5.5 build yet.)*

### Main menu overview

- **`Drive / resume`** / **`Load selected stage`**
- **`01   Stage`** — cycle installed and compiled stages
- **`02   Plan a road`** — A-to-B online route planner (requires `start_routes.cmd`)
- **`03   Garage & paint`** — car, palette/RGB color, transmission, ABS, traction control, brake bias
- **`04   Controls`** — keyboard rebinds, steering response, deadzone
- **`05   Road & atmosphere`** — weather/conditions, driver camera, live Cesium scenery toggle, tile error, tile height trim
- **`06   Advanced video`** — quality preset, hardware Lumen ray tracing, render scale, FPS cap, VSync, HUD, FOV, anisotropic filtering, lens highlights, volumetric fog, sharpening, Windows HDR peak nits
- **`07   Spatial audio`** — master, motor, road, tunnel reflection mix (75% default), spatialization plugin/binaural toggle (see [`unreal-client/docs/Audio.md`](unreal-client/docs/Audio.md))
- **`08   Export to Assetto Corsa`** — exports the selected stage to `Saved\Exports\` as a ZIP and opens Explorer (requires `start_routes.cmd`)
- **`Restart this stage`** · **`Save settings`** · **`Quit to desktop`**

### Starting graphics settings (RTX 4070 / 1440p)

In **`06   Advanced video`**, a quality-first starting point is **1440p**, **High**, **100% render scale**, **16× anisotropic filtering**, and a **60 fps cap** — click **`Apply & save`**. Drop to **85% render scale** if GPU-limited. If you want HDR, turn **HDR On in Windows Settings** *before* enabling it in-game. *(These are starting points, not verified benchmarks.)*

---

## Part C · Drive the Same Roads in Assetto Corsa

Works with the original **Assetto Corsa (PC, Steam)** — no Unreal Engine or `ksEditor` required. Apex Earth never reads or copies your AC cars or game files.

### Option 1 — Instant test (3 prebuilt tracks, no `uv` needed)

1. Download `ApexEarth-AC-LaPera-HD.zip`, `ApexEarth-AC-Stelvio-HD.zip`, and/or `ApexEarth-AC-Malibu-HD.zip` from the [`v1.0-hd` Release](https://github.com/fjhuerta-67/apex-earth/releases/tag/v1.0-hd).
2. **With Content Manager:** drag the ZIP(s) onto Content Manager and click **Install** (top-right).  
   **Without Content Manager:** extract the ZIP directly into your `assettocorsa` folder (containing `acs.exe`) so it creates `content\tracks\apex_...`.
3. Launch **Drive → Practice**, select the track and **1 car** you own, and drive.
   - Works without **Custom Shaders Patch (CSP)**. With **CSP** enabled (and **Pure** if installed), the bundled `extension\ext_config.ini` automatically activates GrassFX, animated `Material_Water`, RainFX (puddles/wet paint), always-on tunnel lighting, and dusk/night street-lamp and window glow.

### Option 2 — Export the other 4 roads or compile any new road

Requires [Step 2 (`C:\Apex`)](#step-2--get-the-project-into-capex) and **`uv`** (no Unreal Engine or Visual Studio needed):

1. Double-click **`C:\Apex\unreal-client\Drive-AC.cmd`**. *(First run downloads Python 3.13 and compiler dependencies.)*
2. Pick a saved stage number (**1–7**), or press **`P`** to search and compile any new A-to-B road (0.25–120 km).
3. When asked about **Sentinel-2 satellite ground color (CC BY 4.0)**, enter **`y`** to download and cache it (under `track-compiler\cache\s2_2016\`), or **`n`** for a 100% offline export.
4. A verified ZIP is saved under **`C:\Apex\unreal-client\Saved\ACExports\`**.
5. Either drag that ZIP onto Content Manager, **or** follow the terminal prompt: **close Assetto Corsa first**, paste your `assettocorsa` folder path (find it via Steam → *Assetto Corsa* → *Manage* → *Browse local files*), and type **`INSTALL`**. The installer stages safely and refuses to overwrite an existing track folder.

#### Non-interactive Command Prompt examples (in `C:\Apex\unreal-client`)
```bat
Drive-AC.cmd --list
Drive-AC.cmd --track monaco-harbour-riviera-f82a0e51 --out C:\Temp\monaco-offline.zip
Drive-AC.cmd --track monaco-harbour-riviera-f82a0e51 --aerial --out C:\Temp\monaco-hd.zip
```

*(You can also trigger exports from inside Apex Earth via **`08   Export to Assetto Corsa`** while `start_routes.cmd` is running; the HTTP API accepts `GET /api/tracks/{track_id}/assetto-corsa.zip?aerial=true`.)*

### Assetto Corsa track features & limits

- **Single-car Practice only:** one pit box (`AC_PIT_0`), hotlap start (`AC_HOTLAP_START_0`), and start (`AC_START_0`). No AI line (`fast_lane.ai`), traffic, or multiplayer grid.
- **A-to-B timing:** `AC_AB_START` at ~40 m and `AC_AB_FINISH` at `length − min(220 m, 10% of length)` with run-off before the striped end-stop wall.
- **Shaders & geometry:** native `ksPerPixel`, `ksPerPixelNM` (DirectX normals + gloss masks), `ksTree` (alpha-tested double-sided foliage with spherical normals), and `ksMultilayer_fresnel_nm` (4 km smooth-blended terrain tiles) with mipmapped DXT1/DXT5 DDS; invisible `1WALL_*` collision walls paired with open corrugated W-beam guardrails, bridge parapets/piers, low curbs, 3D concrete tunnel portals + crown lights, overhead gantries, place signs, km posts, curve chevrons, and braking boards.
- Full details: [`unreal-client/docs/DriveAC.md`](unreal-client/docs/DriveAC.md).

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `Unreal Engine 5.5 not found` | Install UE **5.5** in Epic Games Launcher, or run `set "UE_ROOT=D:\Path\To\UE_5.5"` in Command Prompt before `scripts\build_windows.cmd`. |
| `Incomplete Cesium plugin directory` or checksum mismatch | Delete `C:\Apex\unreal-client\Plugins\CesiumForUnreal` (and `%TEMP%\CesiumForUnreal-55-v2.27.0.zip` if corrupted), then re-run `Build-Windows.cmd`. |
| `Build-Windows.cmd` stops with a compile/cook error | The window stays open — copy the **first** error line and inspect `C:\Apex\unreal-client\Saved\Logs\` (exclude any tokens before sharing). Make sure VS 2022 **Game development with C++** (MSVC v143 + Windows SDK) is installed. |
| First game launch freezes for a minute | Normal first-run DirectX 12 shader compilation; subsequent launches are much faster. |
| `Install uv first` even after installing `uv` | Close and reopen Command Prompt / double-click the `.cmd` again so Windows picks up the updated `PATH`. |
| `02 Plan a road` or `08 Export` can't reach the compiler | Start `C:\Apex\unreal-client\scripts\start_routes.cmd` first and keep that window open (port `8000`). |
| `05 Road & atmosphere` shows `Local terrain` instead of `Cesium token ready` | Launch via `Launch-With-3DTiles.cmd` and verify you entered a **positive integer** Asset ID and a non-empty token. |
| Google 3D Tiles look floating/sunken or missing | Press `[` / `]` to trim height in `0.5 m` steps. Wait for `Streaming 100%`; rural mountains may lack 3D photogrammetry coverage (test **Monaco** or **Malibu** first). |
| `Saved\CarPacks` doesn't exist when importing a car | Launch `ApexEarth.exe` once and exit cleanly, or point to `%LOCALAPPDATA%\ApexEarth\Saved\CarPacks`. |
| `Drive-AC.cmd` says a track is already installed | By design it never overwrites existing folders. Close AC, manually delete `assettocorsa\content\tracks\apex_<name>\`, and install again. |
| Verify a downloaded ZIP isn't corrupted | Run `Get-FileHash ApexEarth-UE55-HD-Full.zip` in PowerShell and compare to `ApexEarth-HD-SHA256.txt`. |

---

## Updating From GitHub

If you cloned the repository into `C:\Apex`, pull new fixes in Command Prompt:

```bat
cd /d C:\Apex
git pull
```

If C++ files, scripts, or materials changed, double-click **`C:\Apex\unreal-client\Build-Windows.cmd`** again to rebuild `ApexEarth.exe` (subsequent builds reuse cached Cesium and unchanged build artifacts).

---

## Repository Layout & Documentation

- `unreal-client/` — UE 5.5 project, C++20 core, Windows `.cmd` launchers, CC0 4K asphalt / 2K concrete + `Env` scans (`Art/Surfaces/`), and tests.
- `track-compiler/` — Python 3.13 route/terrain compiler, FastAPI service, Assetto Corsa `.kn5` exporter, tests, and the 7 precompiled starter stages (`compiled/`).

Detailed docs inside `unreal-client/`:
- [`README.md`](unreal-client/README.md) — technical UE 5.5 reference & build notes
- [`docs/Google3DTiles.md`](unreal-client/docs/Google3DTiles.md) — Cesium ion / Google Photorealistic 3D Tiles setup & terms
- [`docs/DriveAC.md`](unreal-client/docs/DriveAC.md) — Assetto Corsa export guide & technical limits
- [`docs/RealCars.md`](unreal-client/docs/RealCars.md) — importing your own licensed `.glb` cars
- [`docs/ImportGLB.md`](unreal-client/docs/ImportGLB.md) — `APXCAR02` converter format & options
- [`docs/CarPacks.md`](unreal-client/docs/CarPacks.md) — `.car` physics/setup pack format
- [`docs/CarCatalog.md`](unreal-client/docs/CarCatalog.md) — optional 89-car CC0 catalog
- [`docs/Models.md`](unreal-client/docs/Models.md) — custom model, cockpit, and gauge sockets
- [`docs/Audio.md`](unreal-client/docs/Audio.md) — synthesized audio & spatial routing
- [`docs/Surfaces.md`](unreal-client/docs/Surfaces.md) — CC0 surface scans, `Env` pack & runtime materials
- [`docs/AssetSources.md`](unreal-client/docs/AssetSources.md) — third-party asset register & rights

---

## Attributions & Licensing

- **Road & scenery data:** © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) ([ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/)); vector tiles via [OpenFreeMap](https://openfreemap.org/) / [VersaTiles](https://versatiles.org/); search & routing via Nominatim, Valhalla, and OSRM.
- **Elevation:** [AWS Terrain Tiles (Terrarium)](https://registry.opendata.aws/terrain-tiles/). Verify regional source licenses before redistributing compiled elevation.
- **Surface scans:** [ambientCG](https://ambientcg.com/) ([CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/)) — `Asphalt020L`, `Concrete045`, `Grass004`, `Ground068`, `Rock051`, `Gravel021`, `Plaster003`, `Bricks076A`, `Bricks097`, `RoofingTiles012A`, and `Bark014`.
- **Optional Assetto Corsa satellite ground color (`--aerial` and the three `-HD.zip` tracks):** Sentinel-2 cloudless - https://s2maps.eu by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2016 & 2017), CC BY 4.0.
- **Optional live 3D Tiles (UE 5.5 only):** streamed at runtime via [Cesium for Unreal](https://github.com/CesiumGS/cesium-unreal) using your own Cesium ion token. Review and comply with the [Cesium ion Terms of Service](https://cesium.com/legal/terms-of-service/) and [Google Maps Platform Terms of Service](https://cloud.google.com/maps-platform/terms).
- **Not included:** Unreal Engine, Cesium for Unreal binaries, Kunos Assetto Corsa vehicle/game files, Google Maps/Earth/Street View imagery, API keys, or access tokens. Never use Apex Earth for real-world navigation.
