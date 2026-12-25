# Live Google Photorealistic 3D Tiles in Apex Earth (UE 5.5)

Apex Earth's Unreal Engine 5.5 desktop build can stream **Google Photorealistic 3D Tiles** live through **Cesium ion** at runtime, replacing the offline OpenStreetMap terrain and procedural buildings while keeping Apex Earth's smooth road physics, markings, barriers and 1,000 Hz vehicle simulation.

> **Not included in offline builds or Assetto Corsa exports.** Live 3D Tiles require an active Cesium ion account/token, an internet connection, and explicit opt-in each session. Nothing from Google Maps, Google Earth or Street View is bundled, cached offline or exported into Assetto Corsa `.kn5` tracks.

## Quick setup (Windows)

1. Build Apex Earth first using [Build-Windows.cmd](../Build-Windows.cmd) (which downloads and verifies **Cesium for Unreal 2.27.0**).
2. Create or sign in to a [Cesium ion](https://ion.cesium.com/) account and confirm you have access to an authorized globe-referenced 3D Tiles asset (such as **Google Photorealistic 3D Tiles** from Cesium ion's Asset Depot, subject to eligibility and billing).
3. Note the numeric **Asset ID** from your Cesium ion dashboard.
4. Create a **read-only access token** scoped strictly to that single asset. Do not paste it into files, source control, screenshots or logs.
5. Double-click [Launch-With-3DTiles.cmd](../Launch-With-3DTiles.cmd) in `unreal-client` (or copy it beside `ApexEarth.exe` in a packaged build folder).
   - It prompts for your numeric Asset ID and your access token (masked input), passes them only to the launched `ApexEarth.exe` process via `APEX_CESIUM_ASSET_ID` and `APEX_CESIUM_TOKEN`, and clears them when the game exits. Nothing is written to disk or echoed to the console.
   - You can also set `APEX_CESIUM_ASSET_ID` and `APEX_CESIUM_TOKEN` yourself in the same Command Prompt session before running `ApexEarth.exe`.
6. Inside Apex Earth, press **Esc**, open **Road & atmosphere**, confirm the status reads **Local terrain · Cesium token ready**, and turn **Live Cesium scenery** **On**.

## Tuning quality and alignment

- **Detail (Screen Space Error):** defaults to `8` (sharper buildings and trees on mid/high-end GPUs such as an RTX 4070). Lower values request finer geometry and more bandwidth/VRAM; raise to `12`–`16` if streaming lags or GPU memory is tight.
- **LOD transitions:** smooth Cesium LOD transitions are enabled automatically (`SetUseLodTransitions(true)`).
- **Road clipping:** Apex Earth attaches a `UCesiumPolygonRasterOverlay` with `MaterialLayerKey = "Clipping"` and `ExcludeSelectedTiles = true` along the compiled road corridor.
- **Height trim:** press **`[`** and **`]`** while driving to nudge the streamed 3D Tiles up or down in `0.5 m` steps. Because compiled stages use a flat local tangent plane and a different vertical datum from the WGS84 ellipsoid, slight manual trim may be needed on long or steep routes.
- **Fallback:** if coverage is missing, the token fails, or alignment looks wrong, turn **Live Cesium scenery** back **Off** to return immediately to the local terrain and OSM scenery.

## Terms, billing and attribution

- Provider credits remain enabled on screen (`ShowCreditsOnScreen = true`); never remove or obscure them.
- No Google Maps API key is stored in Apex Earth; requests go through Cesium ion using your asset-scoped token.
- Review and comply with the [Cesium ion Terms of Service](https://cesium.com/legal/terms-of-service/), [Google Maps Platform Terms of Service](https://cloud.google.com/maps-platform/terms?utm_campaign=gmp_git_agentskills_v1) (including billing, quotas, regional/prohibited-territory rules, and restrictions against offline caching, scraping or mixing Google content with non-Google maps), [Google Maps End-User Terms](https://maps.google.com/help/terms_maps/?utm_campaign=gmp_git_agentskills_v1), and [Google Privacy Policy](https://policies.google.com/privacy?utm_campaign=gmp_git_agentskills_v1) before enabling or sharing captures/builds.
