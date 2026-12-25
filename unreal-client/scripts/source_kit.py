"""Create a verified UE source kit or separate offline stage pack. No engines, credentials, mods or caches."""
from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path

from surface_tiers import PROFILES, surfaces

ROOT = Path(__file__).resolve().parents[2]
CLIENT = ROOT / 'unreal-client'
SERVER = ROOT / 'track-compiler'
LA_PERA = 'autopista-95d-cuota-la-pera-5f4a830d'
STARTERS = (
    LA_PERA, 'alt-carretera-m-xico-cuernavaca-libr-241cc900',
    'i-5-north-54-disneyland-f397ba39', 'monaco-harbour-riviera-f82a0e51',
    'pacific-coast-highway-malibu-291111e0', 'stelvio-upper-hairpins-27dbf743',
    'stelvio-west-tunnels-bormio-38569e94',
)


def project_files():
    # Do not include generated content, downloaded plugins or machine-specific locks.
    for name in ('README.md', 'ApexEarth.uproject', 'Build-Windows.cmd', 'Add-Car.cmd',
                 'Drive-AC.cmd', 'Import-Car.cmd', 'Launch-With-3DTiles.cmd'):
        yield CLIENT / name
    for pattern in ('Source/*.cs', 'Source/*/*.cs', 'Source/*/Private/*.cpp', 'Source/*/Private/*.h',
                    'Source/*/Public/*.h', 'tests/*.cpp', 'tests/*.py', 'scripts/*.sh', 'scripts/*.cmd',
                    'scripts/*.py', 'Config/Default*.ini', 'docs/*.md', 'Examples/*.car'):
        yield from sorted(CLIENT.glob(pattern))
    yield SERVER / 'pyproject.toml'
    yield from sorted(SERVER.glob('src/track_compiler/*.py'))
    yield from sorted(SERVER.glob('tests/test_*.py'))


def stage_files(stage):
    folder = SERVER / 'compiled' / stage
    meta = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
    if meta['id'] != stage or (folder / 'spline.bin').stat().st_size != meta['sampleCount'] * 19 * 4:
        raise ValueError(f'Incomplete stage: {stage}')
    for name in ('meta.json', 'spline.bin', 'terrain.bin'):
        yield folder / name


def archive(target: Path, profile: str, stages: str, max_bytes: int | None = None):
    target = target.resolve()
    if target.is_relative_to(ROOT):
        raise ValueError('Choose a new archive path outside the project')
    pack = stages == 'pack'
    routes = (LA_PERA,) if stages == 'starter' else STARTERS[1:] if pack else STARTERS
    files = [] if pack else list(project_files())
    for stage in routes:
        files.extend(stage_files(stage))
    for file in files:
        if not file.resolve().is_relative_to(ROOT) or not file.is_file() or file.is_symlink():
            raise ValueError(f'Unexpected input {file}')
    checksums = {}
    with zipfile.ZipFile(target, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        def put(name, data, stored=False):
            if name in checksums:
                raise ValueError(f'Duplicate file: {name}')
            checksums[name] = hashlib.sha256(data).hexdigest()
            bundle.writestr(name, data, compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)

        for file in files:
            name = f'Tracks/{file.parent.name}/{file.name}' if pack else file.relative_to(ROOT).as_posix()
            put(name, file.read_bytes())
        if pack:
            message = ('Apex Earth: six additional stages. Extract Tracks into the game Saved directory. '
                       'Keep the individual stage folders intact. Restart the game. Do not replace personal stages.\r\n'
                       'Stage geometry © OpenStreetMap contributors (ODbL, https://www.openstreetmap.org/copyright); '
                       'OpenFreeMap and Terrarium terrain tiles. See the source kit for full notices.\r\n')
        else:
            scans = {}
            for name, data in surfaces(profile):
                put('unreal-client/Art/Surfaces/' + name, data, True)
                scans[name] = hashlib.sha256(data).hexdigest()
            manifest = {'profile': profile, 'sha256': scans}
            put('unreal-client/Art/Surfaces/profile.json', json.dumps(manifest, indent=2).encode())
            if profile != 'lite':
                env_dir = CLIENT / 'Art' / 'Surfaces' / 'Env'
                credits_path = env_dir / 'credits.json'
                if not credits_path.is_file() or credits_path.is_symlink():
                    raise ValueError(f'Missing or invalid environment surface credits: {credits_path}')
                credits_data = credits_path.read_bytes()
                put('unreal-client/Art/Surfaces/Env/credits.json', credits_data)
                credits = json.loads(credits_data.decode('utf-8'))
                for entry in credits.get('assets', {}).values():
                    for fname, meta in sorted(entry.get('files', {}).items()):
                        fpath = env_dir / fname
                        if not fpath.is_file() or fpath.is_symlink() or not fpath.resolve().is_relative_to(env_dir.resolve()):
                            raise ValueError(f'Missing or invalid environment texture: {fpath}')
                        fdata = fpath.read_bytes()
                        if hashlib.sha256(fdata).hexdigest() != meta['sha256']:
                            raise ValueError(f'Checksum mismatch for {fname}')
                        put('unreal-client/Art/Surfaces/Env/' + fname, fdata, True)
            message = (f'Apex Earth / UE 5.5 source / {profile} surfaces / {len(routes)} stage(s).\r\n'
                       'Extract into a new short path. Read unreal-client/README.md.\r\n'
                       'Original Assetto Corsa: install uv and run unreal-client/Drive-AC.cmd. No Unreal required.\r\n'
                       'Native: Build-Windows.cmd requires Unreal 5.5 and Visual Studio 2022 C++. Cesium is downloaded separately.\r\n'
                       'For live Google Photorealistic 3D Tiles via Cesium ion, run Launch-With-3DTiles.cmd (see docs/Google3DTiles.md).\r\n'
                       'To import your own licensed GLB into the native version, run Import-Car.cmd.\r\n'
                       'Four starter cars; optional CC0 catalog models are not bundled.\r\n')
        put('START-HERE.txt', message.encode('utf-8'))
        bundle.writestr('CHECKSUMS.sha256', ''.join(f'{sha}  {name}\n' for name, sha in checksums.items()))
    with zipfile.ZipFile(target) as bundle:
        if len(set(bundle.namelist())) != len(checksums) + 1:
            raise RuntimeError('Unexpected archive entries')
        for name, sha in checksums.items():
            if hashlib.sha256(bundle.read(name)).hexdigest() != sha:
                raise RuntimeError(f'Archive validation failed: {name}')
    size = target.stat().st_size
    with target.open('rb') as stream:
        print(target.name, len(checksums)+1, 'files, bytes:', size,
              'SHA-256:', hashlib.file_digest(stream, 'sha256').hexdigest())
    if max_bytes and size > max_bytes:
        raise SystemExit(f'Source archive exceeded its {max_bytes:,}-byte budget: {size:,}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--profile', choices=list(PROFILES), default='full')
    parser.add_argument('--stages', choices=['all','starter','pack'], default='all',
                        help='all seven, only La Pera, or the six complementary stages as a separate archive')
    parser.add_argument('--max-bytes', type=int, help='Optional CI size budget for this source ZIP')
    args = parser.parse_args()
    archive(args.output, args.profile, args.stages, args.max_bytes)
