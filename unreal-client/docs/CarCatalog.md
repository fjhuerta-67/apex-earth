# Add a car from the CC0 catalog

Browse **89 fictional cars** (77 rally, 12 street) from Kayque Rotondo’s [Rally Cars Low Poly 3D Models](https://github.com/kayquer/rally-cars-low-poly-3d-models/tree/70d382085dd75faba353426650068d952a760d0a). This is an original, retro low-poly collection with nine body types and seven classes, **not a worldwide catalog of real makes and models**. It includes simple interiors and separate wheels, not detailed scanned cockpits, recorded audio or verified real-world physics. No car models are bundled or fetched at game launch.

## Pick one car

**Windows:** Launch and close the game once to create its garage. Run [Add-Car.cmd](../Add-Car.cmd) with the Windows Python launcher (3.11+) or uv. Search `bombom` for the tested example, select a number, choose the correct existing `CarPacks` directory and confirm. The [prompt](../scripts/garage.py) uses the same CLI below and discloses the inherited settings for Turquesa before you approve. Relaunch after installation. The prompt is separate from the game's menu.

**Terminal:** Run from `unreal-client` with Python 3.11+ (standard library only). Use `python3` or `py -3` if that is your Python command. Both `list` and `search` work offline. Terms are case-insensitive substrings; all must match.

```sh
python scripts/car_catalog.py list
python scripts/car_catalog.py search rally coupe AWD
python scripts/car_catalog.py search street 1974
```

The last command finds `street_hatchback_bombom`, the fictional **Nimbo Bombom 1.3**. With the game closed, this **opt-in** example fetches that car’s physics sheet and model, converts them and adds the car to the editor’s garage:

```sh
python scripts/car_catalog.py fetch street_hatchback_bombom --out Saved/CarSources --install Saved/CarPacks
```

- **Packaged game:** replace `Saved/CarPacks` with the game’s actual [CarPacks folder](CarPacks.md) (quote paths with spaces). Relaunch and select the car in **Garage & paint → Car**.
- **Preview the files first:** omit `--install`. The new `Saved/CarSources/<id>/` holds the original GLB and `<id>.json` physics sheet, editable `<id>.car` setup, converted `<id>.mesh` and `provenance.json`. Only the `.car` and `.mesh` go directly into `CarPacks`, not a subfolder. You can copy those two files manually later. A loose GLB does not load in-game.
- **No overwrites:** an existing staging folder, either destination filename or a duplicate ID in a regular garage pack stops the command. Keep the two runtime filenames and the setup ID in sync. To disable, move both files out of `CarPacks` while the game is closed.
- **Offline:** `--from-file <model.glb>` reads a pinned local model. `--setup-only` skips the model and uses procedural geometry. Both stay offline and inherit a base tune unless you also specify `--spec-file <spec.json>` for a matching original physics sheet. Use a fresh `--out` on repeat runs.
- **Missing sheet:** by default a missing, empty, inconsistent or changed sheet stops the operation **before** the model request. Retry with `--no-spec` to explicitly use only the base physics. In particular, the [Turquesa R5 sheet](https://github.com/kayquer/rally-cars-low-poly-3d-models/blob/70d382085dd75faba353426650068d952a760d0a/specs/rally_hatchback_turquesa.json) has an empty `fisica` object.

```sh
python scripts/car_catalog.py fetch rally_hatchback_turquesa --out Saved/CarSources --no-spec
python scripts/car_catalog.py fetch street_hatchback_bombom --out Saved/Rebuilt --from-file Saved/CarSources/street_hatchback_bombom/street_hatchback_bombom.glb --spec-file Saved/CarSources/street_hatchback_bombom/street_hatchback_bombom.json
```

## What changes in the simulation?

The generated [v1 setup](CarPacks.md) starts from one of four presets. FWD naturally aspirated entries use `sentra_ser_1993`, FWD turbo uses `mini_r58_jcw`, RWD uses `bmw_2002_turbo`, AWD uses `porsche_959`. `--base <preset>` changes that starting point. White is the neutral initial paint tint.

| Data | Treatment |
| --- | --- |
| Publisher’s fictional specs | Apply drive and aspiration, available cylinder count, AWD split, dimensions, tracks, wheel radius, cut RPM, final drive and available gear ratios. The source uses Y up, +Z forward. Subtract CG Z from front axle Z; subtract rear axle Z from CG Z. |
| Running mass | Treat `massa` as running mass; subtract the preset’s initial fuel (Sentra 32, MINI 35, BMW 36, Porsche 48 kg) for `dryMassKg`. Changing the fuel load changes running mass. |
| **Estimated** | Redline ≈ 97% of cutoff. Estimate a full-load curve from `potencia` (watts, cross-checked against catalog metric hp) and `torque` (assumed peak Nm). If peak torque is missing or inconsistent, estimate it from power at 75% of cutoff. Peak-power RPM defaults to 90% of cutoff, raised if necessary to respect peak torque. Idle torque, intermediate shape and falloff are approximations, not dyno data. |
| **Inherited** | Base idle speed, engine placement, inertia, tires, suspension, brakes, aero, assists and any unspecified gears or cylinders. The source does not fully describe these. No sheet means all driving settings stay inherited. |

For example, the [Bombom sheet](https://github.com/kayquer/rally-cars-low-poly-3d-models/blob/70d382085dd75faba353426650068d952a760d0a/specs/street_hatchback_bombom.json) gives 820 kg running mass (788 kg dry on the Sentra preset), 2.24 m wheelbase, four gears, 4.07 final drive, 6,000 RPM cutoff, 98 Nm and 45 kW. The generated curve places that power at an **estimated** 5,400 RPM. Review comments in the setup and the notes in the provenance record; test handling before racing.

[The converter](../scripts/convert_car.py) targets this specific collection, not arbitrary glTF. It normalizes the shell to wheelbase and transfers the embedded body texture. A converted car is not a complete reproduction of the original scene, rig or materials. Only the Bombom sample has been checked end-to-end through file conversion; the remaining catalog entries are indexed, not individually road-tested.

If conversion reports an unsupported model, the command exits unsuccessfully and skips installation. Keep the verified source and setup for [manual Unreal import](Models.md); the reason is recorded in the provenance file. For other licensed cars, use that manual workflow and an independently prepared [car pack](CarPacks.md). This bridge does not accept arbitrary URLs, modified GLBs, game extractions or marketplace login credentials. See [vehicle sourcing notes](AssetSources.md) for real-car alternatives.

## Provenance and checks

The only provider is the author’s public [catalog](https://github.com/kayquer/rally-cars-low-poly-3d-models/blob/70d382085dd75faba353426650068d952a760d0a/catalog.json) under [CC0 1.0](https://github.com/kayquer/rally-cars-low-poly-3d-models/blob/70d382085dd75faba353426650068d952a760d0a/LICENSE). Attribution is optional. The bridge records the author, source URL, license, revision, Git object ID and, when a model is staged, its SHA-256. Retain this record with the original. CC0 is not a license to add someone else’s trademarks or third-party content.

The [CLI](../scripts/car_catalog.py) contains an offline snapshot of the creator’s metadata and per-file sizes and Git object IDs from the same revision. Only `fetch` without an offline option contacts the network: one HTTPS request for the selected physics sheet (unless `--no-spec` or `--spec-file`) and one for the selected model. Paths are fixed to this GitHub release; no redirects or archives. Exact ID, length (at most 4 KiB per sheet and 256 KiB per GLB), Git blob identity, physics bounds and self-contained binary glTF structure must match before conversion. There is no automatic update, bulk mode or execution of model content. A new publisher revision requires rechecking the license, catalog, Git tree and converter compatibility before replacing the snapshot.

Run [offline tests](../tests/test_car_catalog.py) with `python -B tests/test_car_catalog.py`. They use synthetic bytes and temporary directories, not your garage or a live network.
