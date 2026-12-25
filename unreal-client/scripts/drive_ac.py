"""Export an original stage to Assetto Corsa. Only the interactive Windows flow can install it."""
from __future__ import annotations

import argparse
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import zipfile

CLIENT = Path(__file__).resolve().parents[1]
EXPORTS = CLIENT / 'Saved' / 'ACExports'
WINDOWS = sys.platform == 'win32'
STEAM_URI = 'steam://rungameid/244210'
SLUG = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,95}')
# Generated track data only. No executable, script or third-party archive installer.
TRACK_TYPES = {'.kn5', '.ini', '.json', '.png', '.jpg', '.jpeg', '.dds', '.txt', '.csv', '.ai'}
DEVICE = re.compile(r'(?:con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?', re.IGNORECASE)


class Cancelled(Exception):
    pass


def ask(prompt: str) -> str:
    value = input(prompt).strip()
    if value.casefold() == 'q':
        raise Cancelled
    return value


def choose(rows: list, prompt: str):
    while True:
        answer = ask(prompt)
        if answer.isdecimal() and len(answer) < 9 and 1 <= int(answer) <= len(rows):
            return rows[int(answer) - 1]
        print(f'Choose 1 through {len(rows)}, or Q to cancel.')


def label(value) -> str:
    return ''.join(c for c in str(value) if c.isprintable())[:160]


def point(which: str) -> tuple[float, float]:
    from track_compiler.routing import search_places

    text = ask(f'{which} - enter latitude,longitude or a place name: ')
    if not 2 <= len(text) <= 120:
        raise ValueError('Enter a place name or two decimal coordinates.')
    parts = text.split(',')
    try:
        if len(parts) != 2:
            raise ValueError
        lat, lon = map(float, parts)
    except ValueError:
        if not any(c.isalpha() for c in text):
            raise ValueError('Coordinates must be latitude,longitude.') from None
        matches = search_places(text)
        if not matches:
            raise ValueError('No matching places. Try a different name or coordinates.')
        for i, match in enumerate(matches, 1):
            print(f"  {i}. {label(match['name'])}")
        place = choose(matches, f'Choose {which} [number / Q]: ')
        lat, lon = float(place['lat']), float(place['lon'])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError('Latitude must be -90 to 90; longitude -180 to 180.')
    return lat, lon


def plan(base: Path) -> str:
    from track_compiler.pipeline import compile_route
    from track_compiler.routing import fetch_route_candidates

    print('Online planner | 0.25 to 120 km. Names and coordinates go to public mapping services.')
    if ask('Continue online? [y/N] ').casefold() != 'y':
        raise Cancelled
    points = [point('Start A'), point('Finish B')]
    if points[0] == points[1]:
        raise ValueError('Choose different start and finish points.')
    print('Finding road options...')
    routes = fetch_route_candidates(points)
    if not routes:
        raise ValueError('No drivable route preview. Try different endpoints.')
    for i, route in enumerate(routes, 1):
        source = 'OSRM' if route.get('fallbackKey') else 'Valhalla'
        print(f"  {i}. {route['lengthKm']:.2f} km | {label(route['tag'])} | "
              f"{label(route['primaryRoad'])} | {source}")
    route = choose(routes, 'Choose the route to compile [number / Q]: ')
    legs, key = route.get('encodedPolylines'), route.get('fallbackKey')
    if bool(legs) == bool(key):
        raise ValueError('Missing or ambiguous preview geometry. Preview the route again.')
    name = ask('Stage name [Enter for road name]: ') or None
    print('Building the selected road, elevation and scenery. This can take a few minutes...')
    # An OSRM preview is keyed in the current compiler process. Do not reroute
    # from just the endpoints if the chosen path expires or cannot be matched.
    meta = compile_route(waypoints=points, base_dir=base, name=name,
                         encoded_polylines=legs or None, maneuvers_raw=route.get('maneuvers'),
                         fallback_key=key or None, require_selected_path=True)
    print(f"Compiled: {label(meta['name'])} ({meta['lengthM'] / 1000:.2f} km)")
    return meta['id']


def browse(base: Path, list_only: bool) -> str | None:
    from track_compiler.pipeline import list_compiled_tracks

    rows = list_compiled_tracks(base)
    print('\nSaved stages | OpenStreetMap contributors | newest first')
    if not rows:
        print('  No saved stages yet.')
    for i, row in enumerate(rows, 1):
        print(f"  {i:2}. {row['lengthM'] / 1000:6.2f} km | {label(row['name'])} | {label(row['id'])}")
    if list_only:
        return None
    print('   P. Plan a new A to B stage online\n   Q. Exit')
    while True:
        answer = ask('Choose a stage number, P or Q: ')
        if answer.casefold() == 'p':
            return plan(base)
        if answer.isdecimal() and len(answer) < 9 and 1 <= int(answer) <= len(rows):
            return rows[int(answer) - 1]['id']
        print('Enter a number from the list, P or Q.')


def valid_id(value: str) -> str:
    if not isinstance(value, str) or not SLUG.fullmatch(value) or DEVICE.fullmatch(value):
        raise ValueError('Expected a track ID from --list, not a path.')
    return value


def stage_folder(base: Path, slug: str) -> Path:
    compiled = (base / 'compiled').resolve()
    folder = compiled / valid_id(slug)
    if not (folder / 'meta.json').is_file() or folder.resolve() != folder:
        raise ValueError('No such compiled stage. Use --list to see the available IDs.')
    return folder


def members(archive: zipfile.ZipFile, track_id: str) -> dict[Path, zipfile.ZipInfo]:
    """Accept the compiler's one track only, using Windows path semantics on all hosts."""
    prefix = f'content/tracks/{valid_id(track_id)}/'
    files = {}
    seen = set()
    for item in archive.infolist():
        if (item.orig_filename != item.filename or not item.filename.startswith(prefix)
                or stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG)):
            raise ValueError('Expected only regular files inside the selected track.')
        relative = item.filename[len(prefix):]
        parts = relative.split('/')
        if any(not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*', s) or s.endswith('.')
               or DEVICE.fullmatch(s) for s in parts):
            raise ValueError('Invalid track file name.')
        path = Path(*parts)
        if relative.casefold() in seen or path.suffix.lower() not in TRACK_TYPES:
            raise ValueError('Duplicate or unsupported track file.')
        files[path] = item
        seen.add(relative.casefold())
    for required in (Path(track_id + '.kn5'), Path('ui/ui_track.json')):
        if required not in files or not files[required].file_size:
            raise ValueError(f'Incomplete track: missing {required}.')
    return files


def save_zip(payload: bytes, track_id: str, out: Path | None) -> Path:
    if out is not None and out.suffix.casefold() != '.zip':
        raise ValueError('--out must name a new .zip file.')
    path = out if out is not None else EXPORTS / f'{track_id}.zip'
    path.parent.mkdir(parents=True, exist_ok=True)
    suffix = 1
    while True:
        try:
            with path.open('xb') as stream:
                stream.write(payload)
            return path.absolute()
        except FileExistsError:
            if out is not None:
                raise ValueError(f'{out} already exists. Choose a new ZIP name.') from None
            suffix += 1
            path = EXPORTS / f'{track_id}-{suffix}.zip'


def install_target(root: Path, track_id: str) -> Path:
    if not root.is_absolute() or not (root / 'acs.exe').is_file():
        raise ValueError('Select the full Assetto Corsa folder containing acs.exe.')
    root = root.resolve(strict=True)
    tracks = root / 'content' / 'tracks'
    if not tracks.is_dir():
        raise ValueError('Missing content/tracks. Use the original Assetto Corsa installation folder.')
    for path in (tracks.parent, tracks):
        if path.is_symlink() or getattr(path.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Linked content or tracks folders are not supported. Use the ZIP instead.')
    target = tracks / valid_id(track_id)
    if os.path.lexists(target):
        raise FileExistsError(f'Already installed or occupied: {target}. Nothing replaced.')
    return target


def offer_install(archive: zipfile.ZipFile, files: dict[Path, zipfile.ZipInfo], track_id: str) -> None:
    print('\nOptional: close Assetto Corsa first. Steam > Library > Assetto Corsa > Manage > Browse local files.')
    selected = ask('Paste the game folder, or press Enter to keep only the ZIP: ').strip('"')
    if not selected:
        return
    root = Path(selected)
    target = install_target(root, track_id)
    print(f'Create this new track folder only:\n  {target}')
    if ask('Type INSTALL to confirm [Enter to skip]: ').upper() != 'INSTALL':
        return
    # Stage on the same volume. On Windows rename fails if the destination
    # appeared during extraction; never use replace(), merge, or extractall().
    if install_target(root, track_id) != target:
        raise ValueError('Installation folder changed. Try again.')
    with tempfile.TemporaryDirectory(prefix='.apex-', dir=target.parent) as staging:
        pending = Path(staging) / track_id
        for path, info in files.items():
            output = pending / path
            output.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, output.open('xb') as dest:
                shutil.copyfileobj(source, dest)
        pending.rename(target)
    print(f'Installed: {target}')
    print('Choose Practice, select this track and pick a car you own in Assetto Corsa or Content Manager.')
    if ask('Open Assetto Corsa through Steam now? [y/N] ').casefold() == 'y':
        try:
            os.startfile(STEAM_URI)
        except OSError:
            print('Steam did not open. Start Assetto Corsa manually; the track is already installed.')


def export(base: Path, slug: str, out: Path | None, interactive: bool, *, aerial: bool = False) -> None:
    from track_compiler.ac_export import ac_id, build_package

    folder = stage_folder(base, slug)
    track_id = valid_id(ac_id(slug))
    use_aerial = aerial
    if interactive and not aerial:
        ans = ask('Download optional Sentinel-2 satellite ground color (CC BY 4.0, cached)? [y/N] ')
        use_aerial = ans.casefold() == 'y'
    print(f'Building {track_id}' + (' (with Sentinel-2 aerial color)...' if use_aerial else ' ...'))
    payload = build_package(folder, aerial=use_aerial, cache_dir=base / 'cache')
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        files = members(archive, track_id)
        if archive.testzip() is not None:
            raise ValueError('Generated ZIP failed its integrity check.')
        info = json.loads(archive.read(files[Path('ui/ui_track.json')]))
        print(f"Track: {label(info.get('name') or track_id)}")
        print(f'ZIP saved: {save_zip(payload, track_id, out)}')
        if interactive and WINDOWS:
            offer_install(archive, files, track_id)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument('--list', action='store_true', help='list saved stages without network requests')
    action.add_argument('--track', metavar='ID', help='export one saved stage, ZIP only, no prompts')
    action.add_argument('--plan', action='store_true', help='open the interactive online planner')
    parser.add_argument('--out', type=Path, metavar='FILE.zip', help='new ZIP path (default: Saved/ACExports)')
    parser.add_argument('--aerial', action='store_true',
                        help='blend cached EOX Sentinel-2 cloudless 2016 (CC BY 4.0) satellite ground color')
    args = parser.parse_args(argv)
    if args.list and (args.out or args.aerial):
        parser.error('--list does not produce a ZIP')
    base = Path(os.environ.get('TRACK_COMPILER_DIR', CLIENT.parent / 'track-compiler'))
    try:
        print('APEX EARTH  /  Drive in Assetto Corsa')
        if args.track is not None:
            slug = args.track
        elif args.plan:
            slug = plan(base)
        else:
            slug = browse(base, args.list)
        if slug is not None:
            export(base, slug, args.out, interactive=args.track is None, aerial=args.aerial)
        return 0
    except (Cancelled, EOFError, KeyboardInterrupt):
        print('\nStopped. Any completed export or installation is unchanged.')
        return 0
    except (ImportError, OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile) as exc:
        print(f'Drive in Assetto Corsa: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
