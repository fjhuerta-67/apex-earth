# Vehicle audio · Unreal Engine 5.5

**No recordings are bundled.** Each car is audible without downloads: the fallback is an original 48 kHz procedural approximation, not a dyno capture, a manufacturer sound pack, or a calibrated acoustic model. Supply recordings you own or are licensed to redistribute in games for more authentic sound.

## Import recordings

1. In the Content Browser, import **mono** WAVs as **Sound Wave** assets in `Content/Cars/<id>/Audio/` (Unreal path `/Game/Cars/<id>/Audio/`). Factory IDs: `mini_r58_jcw`, `porsche_959`, `bmw_2002_turbo`, `sentra_ser_1993`. A custom car can use its own ID. The runtime loads cooked Unreal assets, not loose WAVs.
2. Use the exact asset names below. Enable **Looping** on every asset except `Impact`. Trim seamless, DC-free loops, align engine and exhaust firing cycles, match loudness across adjacent stems and leave peak headroom. Start with 48 kHz mono at normal pitch and volume. Do not bake stereo panning, tunnel reflections, or cabin filtering into the recordings.
3. Save and restart the drive or change cars. The set is discovered once per car change. Keep `/Game/Cars` in **Project Settings → Packaging → Additional Asset Directories to Cook** for packaged builds. Review the log for rejected channel counts or loop settings. Missing or incompatible recordings fall back independently.

| Asset names | Source material |
| --- | --- |
| `Engine_Load_1000`, `Engine_Load_2000`, `Engine_Load_4000`, `Engine_Load_6000` | Engine bay, on throttle, held at the indicated RPM |
| `Engine_Coast_1000`, `Engine_Coast_2000`, `Engine_Coast_4000`, `Engine_Coast_6000` | Same microphone, off throttle |
| `Exhaust_Load_1000` … `Exhaust_Load_6000`, `Exhaust_Coast_1000` … `Exhaust_Coast_6000` | Tailpipe, same four anchors and two load states |
| `Turbo` | Spool loop for the turbo MINI, BMW and Porsche only |
| `Road_FL`, `Road_FR`, `Road_RL`, `Road_RR` | Independent rolling beds; avoid four identical in-phase copies. Slip cues stay procedural. |
| `Wind`, `Rain` | Continuous airflow and roof patter |
| `Impact` | **Non-looping** short body thump/crunch |

Example: at 3,000 RPM and 75% throttle, the engine uses 37.5% each of the 2,000/4,000 load stems and 12.5% each of the corresponding coast stems. An absent stem contributes its weight to synthesis. Playback pitch follows current RPM divided by reference RPM, limited to 0.5–2×. Check the mix in cockpit and chase cameras before committing a recording set.

## Tunnel reflections

**Configuration → Spatial audio → Tunnel reflections** controls the added reflections only. The default is **75%**. At **0%** the room returns no audio; the dry vehicle keeps its own panning and level. Rain still fades under cover and airflow falls off. The route must flag a tunnel segment; a visually enclosed mesh alone does not trigger the effect.

- On entry, the return rises over 450 ms. It falls over 600 ms on exit. A short sample-by-sample ramp smooths level changes and mute. Each vehicle owns one private `USoundSubmix`; dry mono components, including imported Sound Waves, keep their ordinary output and send a copy to this bus only when needed.
- The wet-only effect filters the downmix, takes three early taps per side (10.5–47 ms), then mixes four damped delay lines with an energy-preserving Householder reflection and 0.77 feedback. Delay lengths scale with the device sample rate. The return goes to front left/right, or folds to mono. It does not run another HRTF, drive LFE, or process the master mix. External spatializers that bypass UE submix sends require their own routing validation.
- This is a designed response, not measured acoustics or tunnel geometry tracing. Check exposed and covered portions of the same route at 0%, 75%, and 100%. In particular, confirm an imported engine loop still feeds the room, and that the original dry sound is not duplicated when paused or outside.

## Spatial output on Windows

**Configuration → Spatial audio → Spatialization** selects the project default or requests Unreal's HRTF path for all vehicle emitters. The second choice is a request to an installed renderer, not an Atmos encoder or a guarantee of height-channel playback. Changing it recreates the emitters. Use the default unless the correct plugin has been configured and tested.

The default uses **UE Audio Mixer speaker panning**, not an Atmos encoder or an object stream. Each mono source follows the pawn: engine and compressor at the engine bay (behind the driver in the 959), tailpipe behind the rear axle, individual tire contacts, windshield, roof and underbody. The active camera supplies the listener. The cockpit mix filters and attenuates exterior sources; switching cameras does not restart voices.

- **Speakers or ordinary headphones:** first validate the game with Windows spatial processing off and the correct Windows speaker layout. Stereo does not give discrete height channels.
- **Windows spatial sound:** in **Settings → System → Sound**, choose the output device and its **Spatial sound** setting. Select Windows Sonic for Headphones, or an available licensed provider such as Dolby Atmos for Headphones or DTS Headphone:X. HDMI home-theater options depend on the device, software and receiver. Selecting a Windows output format does **not** convert the game's panned mix into individual spatial objects.
- **Optional renderer:** for a verified UE 5.5–compatible plugin, enable it and choose its Windows **Spatialization Plugin** in Project Settings. Create a **Sound Attenuation** asset at `/Game/Cars/VehicleSpatialization`, choose the plugin's required spatialization method (typically **Binaural**) and settings, and retest in a Windows build. The runtime copies this asset's settings onto all car emitters; without it, the defaults are a 260 cm inner radius and 6,500 cm falloff. Do not stack a stereo headphone HRTF and a second virtual-surround effect. Native Windows dynamic objects require a renderer explicitly implementing that path and separate endpoint validation.

References: [Epic: Sound Attenuation](https://dev.epicgames.com/documentation/en-us/unreal-engine/sound-attenuation-in-unreal-engine?application_version=5.5), [Epic: USoundWaveProcedural](https://dev.epicgames.com/documentation/en-us/unreal-engine/API/Runtime/Engine/Sound/USoundWaveProcedural?application_version=5.5), [Microsoft: Spatial Sound for app developers](https://learn.microsoft.com/en-us/windows/win32/coreaudio/spatial-sound).

## Integration and checks

- `FApexSound` is a non-UObject. Initialize it after creating the pawn root, call `Update` once per game frame, and `Stop` at `EndPlay`. Engine, road and master controls are linear 0–1 gains; a master value of zero mutes the car. Call `SetTunnelMix` with a normalized 0–1 level. Active sources fade out over 18 ms on mute, including pause; silent procedural voices and idle impacts release their mixer slots. Voice callbacks write mono PCM directly to UE buffers, not via a refill queue. Game controls are atomic. The delay storage is allocated once at effect setup (40,336 bytes at 48 kHz). Scoped FTZ/DAZ is local to x64 DSP work; neither the voice nor room render loop allocates or takes locks.
- Four-stroke firing frequency is `rpm × cylinders / 120`. Turbo spool and lift-off use a throttle/RPM estimate, not measured boost. Tire noise responds to contact, load, slip, wheel speed and surface. Wetness estimates rain; open-air patter and wind respond separately to the tunnel flag. Impacts are inferred from large velocity changes and vertical G, not collision events. The physical acoustics of a tunnel and occlusion by scenery are not simulated.
- From the project root, run `g++ -std=c++20 -O2 -ISource/ApexEarthCore/Public tests/audio_model.cpp -o build/audio-model` (create `build` if necessary) and run `build/audio-model`. These tests exercise portable mixing, PCM generation, wet-only impulses, decay, channel handling, slider bypass and buffer continuity from 16 to 192 kHz, **not** Unreal playback. Unreal builds require the `Engine`, `SignalProcessing` and `AudioExtensions` modules; the private reflected wave and preset are processed by UHT.
- On Windows, test PIE and a packaged build with and without a recording set. Verify front/rear direction while moving the listener, single-wheel gravel and skids, lift-off, Sentra without turbo, tunnel entry/exit in rain, master mute, car swaps, rewind and exiting the level. Check for underruns and clipping under rendering load. Confirm actual speaker/headphone routing on the intended endpoint. In Audio Insights, verify wheel, wind, rain, turbo and impact voices disappear at dry idle, and all vehicle voices stop on pause. Validate the room submix also goes silent on pause, has no dry bleed on bypass, and is removed on a car change or `EndPlay`.
