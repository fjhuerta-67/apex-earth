"""Import one original or licensed local GLB into an existing Apex Earth garage."""
from __future__ import annotations

import argparse
from contextlib import suppress
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import sys
import tempfile
from urllib.parse import urlsplit

import car_catalog
import garage


ROOT = Path(__file__).resolve().parents[1]
MAX_GLB = 128 * 1024 * 1024
MAX_TUNE = 32768
FORWARD = ('+Z', '-Z', '+X', '-X')
ATLASES = (512, 1024, 2048)
SOURCES = '''Optional reference leads only. No files or permissions are supplied here.

Porsche 959 | Yakpower | CC BY-SA 4.0 | Fusion 360 and Substance Painter
https://sketchfab.com/3d-models/porsche-959-0530aa8fa4b74427a71c961a5bdd7087

1991–1994 Nissan B13 Sentra SE-R PROGRESS | ICantModel123 | CC Attribution | unfinished
https://sketchfab.com/3d-models/1991-1994-nissan-b13-sentra-se-r-progress-dcc9c509847949fd809ec8f9f6c54557

Verify authorship, current license, attribution, ShareAlike where applicable,
and any third-party rights. Do not use game extractions. See docs/RealCars.md.'''

# Mirror the inherited values involved in ApexCarPack.cpp cross-field checks.
# Display label, drive, redline, limiter, length, width, height, CG height,
# front/rear axle distances and front/rear track in metres.
PRESETS = {
    'mini_r58_jcw': ('2013 MINI JCW Coupe', 'FWD', 6650, 6850, 3.758, 1.683, 1.385, .48, .962, 1.505, 1.453, 1.461),
    'porsche_959': ('1987 Porsche 959', 'AWD', 7200, 7450, 4.26, 1.84, 1.28, .44, 1.318, .954, 1.504, 1.55),
    'bmw_2002_turbo': ('1974 BMW 2002 Turbo', 'RWD', 6400, 6600, 4.22, 1.63, 1.41, .54, 1.175, 1.325, 1.375, 1.362),
    'sentra_ser_1993': ('1993 Nissan Sentra SE-R', 'FWD', 7300, 7500, 4.326, 1.669, 1.346, .51, .924, 1.507, 1.435, 1.41),
}
BOUNDS = {
    'dryMassKg': (400, 4500), 'lengthM': (2.1, 7), 'widthM': (1, 2.7), 'heightM': (.7, 2.7),
    'frontAxleDistM': (.5, 2.8), 'rearAxleDistM': (.5, 2.8), 'cgHeightM': (.22, .95),
    'frontTrackM': (.9, 2.4), 'rearTrackM': (.9, 2.4),
    'frontWheelRadiusM': (.2, .55), 'rearWheelRadiusM': (.2, .55),
    'inertiaPitch': (100, 10000), 'inertiaYaw': (100, 10000), 'inertiaRoll': (60, 5000),
    'idleRpm': (400, 4500), 'redlineRpm': (1800, 21000), 'revLimiterRpm': (1800, 22000),
    'finalDrive': (1, 7), 'shiftTimeS': (.01, 1), 'awdFrontTorqueSplit': (0, 1),
    'dragCoeffBase': (.1, 1.2), 'frontalAreaM2': (.8, 5), 'cylinders': (1, 16),
    'maxBrakeTorqueFrontNm': (300, 15000), 'maxBrakeTorqueRearNm': (200, 12000),
    'frontSpringNPerM': (9000, 300000), 'rearSpringNPerM': (9000, 300000),
    'brakeBiasFront': (.45, .8), 'steeringLockDeg': (180, 1440),
    'frontLatGrip': (.5, 2.5), 'rearLatGrip': (.5, 2.5),
    'frontLongGrip': (.5, 2.5), 'rearLongGrip': (.5, 2.5),
}
OPTIONS = {'drive': ('FWD', 'RWD', 'AWD'), 'aspiration': ('NA', 'TURBO'), 'enginePosition': ('front', 'rear')}


def label(text, field, limit):
    if not text or not text.strip() or not text.isprintable() or len(text.encode('utf-8')) > limit:
        raise ValueError(f'{field} must be one nonempty printable line, up to {limit} UTF-8 bytes')
    return text.strip()


def validate_id(key):
    if (not re.fullmatch('[a-z0-9_]{1,48}', key) or key in PRESETS
            or re.fullmatch('con|prn|aux|nul|com[0-9]|lpt[0-9]', key)):
        raise ValueError('Choose a new, non-reserved ID: 1–48 lowercase ASCII letters, digits or underscores')


def local_path(path):
    """Reject remote paths and links before using the supplied local location."""
    if not path or str(path).replace('\\', '/').startswith('//') or '://' in str(path):
        raise ValueError('Use a local file or directory, not a URL or network path')
    path = path.expanduser().absolute()
    if os.name == 'nt' and (path.drive.startswith('\\') or any(':' in p for p in path.parts[1:])):
        raise ValueError('Use a local disk path without alternate streams')
    for component in (*reversed(path.parents), path):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError('Use a regular local path, not a symlink or junction')
    return path


def read_source(path, extension, limit):
    path = local_path(path)
    if path.suffix.lower() != extension or not path.is_file() or not 0 < path.stat().st_size <= limit:
        raise ValueError(f'Expected a nonempty {extension} file of at most {limit:,} bytes')
    with path.open('rb') as stream:
        data = stream.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError(f'Invalid {extension} file size')
    return data


def numeric(text, minimum, maximum, key):
    if not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?', text):
        raise ValueError(f'Invalid number in {key}')
    value = float(text)
    if not minimum <= value <= maximum:
        raise ValueError(f'{key} must be between {minimum} and {maximum}')
    return value


def validate_overrides(fields, base):
    """Fail before installation, rather than leave an unusable car in the garage."""
    _, drive, redline, limit, length, width, height, cg, front, rear, tf, tr = PRESETS[base]
    numbers = dict(idleRpm=car_catalog.BASES[base][1], redlineRpm=redline, revLimiterRpm=limit,
                   lengthM=length, widthM=width, heightM=height, cgHeightM=cg, frontAxleDistM=front,
                   rearAxleDistM=rear, frontTrackM=tf, rearTrackM=tr, awdFrontTorqueSplit=.4 if drive == 'AWD' else 0)
    for key, text in fields.items():
        if key in BOUNDS:
            numbers[key] = numeric(text, *BOUNDS[key], key)
            if key == 'cylinders' and not numbers[key].is_integer():
                raise ValueError('Expected an integer cylinder count')
        elif key in OPTIONS:
            if text not in OPTIONS[key]:
                raise ValueError(f'Invalid {key}')
        elif key == 'colors':
            colors = text.split(',')
            if len(colors) > 32 or not all(re.fullmatch('#[0-9a-fA-F]{6}', c.strip()) for c in colors):
                raise ValueError('Expected 1–32 comma-separated #RRGGBB colors')
        elif key == 'gears':
            ratios = [numeric(x.strip(), .2, 6, key) for x in text.split(',')]
            if not 2 <= len(ratios) <= 10 or any(a <= b for a, b in zip(ratios, ratios[1:])):
                raise ValueError('Expected 2–10 decreasing forward gear ratios')
        elif key == 'torqueNm':
            points = text.split(',')
            if not 2 <= len(points) <= 64:
                raise ValueError('Expected 2–64 torque points')
            previous = -1
            for point in points:
                rpm, _, torque = point.partition(':')
                speed = numeric(rpm.strip(), 0, 25000, key)
                numeric(torque.strip(), 0, 3000, key)
                if speed <= previous:
                    raise ValueError('Torque RPM values must be strictly increasing')
                previous = speed
        else:
            raise ValueError(f'Unknown tune field: {key!r}')
    if fields.get('drive', drive) == 'AWD' and not 0 < numbers['awdFrontTorqueSplit'] < 1:
        raise ValueError('AWD needs a front torque split strictly between zero and one')
    if (not numbers['idleRpm'] < numbers['redlineRpm'] <= numbers['revLimiterRpm']
            or numbers['frontAxleDistM'] + numbers['rearAxleDistM'] >= numbers['lengthM']
            or max(numbers['frontTrackM'], numbers['rearTrackM']) > numbers['widthM']
            or numbers['cgHeightM'] >= numbers['heightM']):
        raise ValueError('Tune has inconsistent RPM limits or dimensions with this base')


def build_tune(key, name, base, original=None):
    validate_id(key)
    name = label(name, 'Display name', 80)
    comments, fields = [], {}
    if original is not None:
        if b'\0' in original or len(original) > MAX_TUNE:
            raise ValueError('Expected UTF-8 car pack v1, up to 32 KiB')
        for line in original.decode('utf-8-sig').split('\n'):
            line = line.strip(' \t\r')
            if not line:
                continue
            if line.startswith(';'):
                comments.append(line)
                continue
            field, _, value = (s.strip(' \t\r') for s in line.partition('='))
            if not field or not value or field in fields or not value.isprintable():
                raise ValueError(f'Invalid or duplicate tune field: {field!r}')
            fields[field] = value
        if fields.pop('version', None) != '1' or fields.pop('base', None) != base:
            raise ValueError('Choose a complete v1 tune with the same base as the import')
        validate_id(fields.pop('id', ''))
        label(fields.pop('name', None), 'Tune name', 80)
        validate_overrides(fields, base)
    fields.setdefault('colors', '#FFFFFF,#C01A30,#123D64,#26272A')
    lines = ['; Imported local model. Unspecified settings inherit the simulation base.',
             f'; Keep the credit and rights record: {key}.provenance.json',
             'version=1', f'id={key}', f'name={name}', f'base={base}', *comments]
    lines.extend(f'{field}={value}' for field, value in fields.items())
    result = ('\n'.join(lines) + '\n').encode('utf-8')
    if len(result) > MAX_TUNE:
        raise ValueError('Result exceeds 32 KiB. Shorten the source tune comments.')
    return result


def publish(folder, files):
    """Link complete local files exclusively, installing the discoverable manifest last."""
    linked = []
    try:
        for source in files:
            destination = folder / source.name
            destination.hardlink_to(source)
            linked.append((source, destination))
    except (OSError, KeyboardInterrupt):
        # Only undo our own new links; never replace or delete an existing file.
        for source, destination in reversed(linked):
            with suppress(OSError):
                if not destination.is_symlink() and destination.samefile(source):
                    destination.unlink()
        raise


def convert(data, path, options):
    # Keep help, browsing, cancellation and setup validation dependency-free.
    from import_glb import convert_glb
    return convert_glb(data, path, **options)


def install(args):
    if not args.authorized:
        raise ValueError('Confirm rights to use and convert this model and tune with --authorized')
    key = args.id
    validate_id(key)
    name = label(args.name, 'Display name', 80)
    credit = label(args.credit, 'Credit', 256)
    license_text = label(args.license, 'License or permission', 512)
    source = label(args.source, 'Source reference', 1024)
    if '://' in source:
        parsed = urlsplit(source)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None or parsed.query:
            raise ValueError('Use a public HTTPS source link without credentials/query parameters, or a note')
    folder = local_path(args.garage)
    if folder.name.casefold() != 'carpacks' or not folder.is_dir():
        raise ValueError('Choose an existing Saved/CarPacks directory. Launch the game once first.')
    car_catalog.check_garage(folder, key)
    car_catalog.require_new(folder / f'{key}.provenance.json')
    for item, low, high in [('wheelbase', .001, 10000), ('center', -100000, 100000), ('ground', -100000, 100000)]:
        value = getattr(args, item)
        if value is not None and not low <= value <= high:
            raise ValueError(f'Expected {item} in [{low}, {high}]')
    if args.exclude is not None:
        if len(args.exclude) > 256:
            raise ValueError('Use an exclusion pattern of 256 characters or fewer')
        re.compile(args.exclude, re.IGNORECASE)
    options = {field: getattr(args, field) for field in ('forward', 'wheelbase', 'center', 'ground', 'exclude', 'atlas')}
    original = read_source(args.tune, '.car', MAX_TUNE) if args.tune else None
    pack = build_tune(key, name, args.base, original)
    data = read_source(args.model, '.glb', MAX_GLB)
    if len(data) < 20 or struct.unpack_from('<4sII', data) != (b'glTF', 2, len(data)):
        raise ValueError('Expected a self-contained binary glTF 2.0 model')
    with tempfile.TemporaryDirectory(dir=folder, prefix='.apex-import-') as tmp:
        work = Path(tmp)
        mesh = work / f'{key}.mesh'
        tune = work / f'{key}.car'
        record = work / f'{key}.provenance.json'
        report = convert(data, mesh, options)
        tune.write_bytes(pack)
        with mesh.open('rb') as stream:
            mesh_sha256 = hashlib.file_digest(stream, 'sha256').hexdigest()
        provenance = {
            'id': key, 'name': name, 'base': args.base, 'authorized_by_importer': True,
            'created_utc': datetime.now(timezone.utc).isoformat(),
            'credit': credit, 'license': license_text, 'source': source,
            'input': {'file': args.model.name, 'sha256': hashlib.sha256(data).hexdigest()},
            'source_tune': None if original is None else {
                'file': args.tune.name, 'sha256': hashlib.sha256(original).hexdigest()},
            'changes': 'Converted GLB to Apex runtime mesh; paired with editable v1 tune.',
            'options': options, 'conversion': report,
            'mesh_sha256': mesh_sha256, 'initial_tune_sha256': hashlib.sha256(pack).hexdigest(),
        }
        record.write_text(json.dumps(provenance, indent=2, ensure_ascii=False, allow_nan=False) + '\n', encoding='utf-8')
        publish(folder, [record, mesh, tune])
    print(f'Installed {name} ({key}) in {folder}.')
    print(f"{report['triangles']:,} triangles | {report['atlas']} px atlas | {report['wheelbase']:g} source wheelbase")
    for warning in report.get('warnings', []):
        print('Warning:', ''.join(c for c in warning if c.isprintable()))
    print(f'Restart the game and choose Garage & paint > Car. Edit {key}.car with the game closed.')
    return 0


def ask(prompt, default=''):
    hint = f' [{default}]' if default else ''
    return input(f'{prompt}{hint}: ').strip() or default


def choose(prompt, choices):
    for i, value in enumerate(choices, 1):
        print(f'  {i}. {value}')
    text = ask(prompt).strip('"')
    if text.isdecimal() and 1 <= int(text) <= len(choices):
        return list(choices)[int(text) - 1]
    return text


def wizard(args):
    print('APEX EARTH  /  IMPORT A LOCAL CAR')
    print('Close the game first. Use a model you created or have permission to convert.')
    print('The importer converts a body shell. Physics, wheels and cockpit come from a base car.')
    while True:
        text = ask('Local .glb path (S for source leads, Enter to cancel)').strip('"')
        if not text:
            return False
        if text.casefold() != 's':
            break
        print(SOURCES)
    args.model = Path(text)
    args.name = ask('Garage display name', args.model.stem)
    slug = re.sub('[^a-z0-9]+', '_', args.name.lower()).strip('_') or 'car'
    args.id = ask('New car ID', 'local_' + slug[:42])
    validate_id(args.id)
    print('\nChoose the starting physics and cockpit:')
    bases = {f'{item[0]} ({item[1]})': key for key, item in PRESETS.items()}
    selected = choose('Base number', bases)
    args.base = bases.get(selected, selected)
    if args.base not in PRESETS:
        raise ValueError('Choose a listed base car')
    text = ask('Optional matching .car tune path (Enter for base settings)').strip('"')
    args.tune = Path(text) if text else None
    folders = garage.locations(ROOT)
    print('\nChoose an existing CarPacks directory. If none are listed, paste its path.')
    text = choose('Folder number or path', folders)
    if not text:
        return False
    args.garage = Path(text)
    if ask('Adjust orientation, fit, parts or atlas? (y/N)').casefold() == 'y':
        args.forward = ask('Source front (+Z, -Z, +X, -X; Y up)', '+Z').upper()
        print('Leave measurements blank for automatic fitting. Use the GLB’s own units.')
        for field, prompt in [('wheelbase', 'Axle spacing'), ('center', 'Axle midpoint along front axis'),
                              ('ground', 'Road height on Y axis')]:
            raw = ask(prompt)
            setattr(args, field, float(raw) if raw else None)
        exclude = ask('Exclude names by regex (Enter for automatic, KEEP for none)')
        args.exclude = '' if exclude == 'KEEP' else exclude or None
        args.atlas = int(ask('Texture size: 512, 1024 or 2048', '1024'))
        if args.forward not in FORWARD or args.atlas not in ATLASES:
            raise ValueError('Choose a supported forward axis and atlas size')
    print('\nKeep original author and usage records. Do not enter private keys or signed download URLs.')
    args.credit = ask('Artist / required credit')
    args.license = ask('License name and terms or permission reference')
    args.source = ask('Public source URL or local project reference')
    print(f'\n{args.name}  |  {args.id}  |  {args.base}  |  {args.garage}')
    print('I have the right to convert and use this model, textures and tune. No game rips.')
    args.authorized = ask('Type IMPORT to confirm rights and install; anything else cancels') == 'IMPORT'
    return args.authorized


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
                                     epilog='With no arguments, open the interactive importer.')
    parser.add_argument('model', type=Path, nargs='?', help='Single local binary glTF 2.0 file (.glb)')
    parser.add_argument('--sources', action='store_true', help='Print two offline reference leads and exit')
    parser.add_argument('--id', help='New car ID: lowercase ASCII, digits or underscores')
    parser.add_argument('--name', help='Display name, up to 80 UTF-8 bytes')
    parser.add_argument('--base', choices=PRESETS, help='Starting cockpit and physics')
    parser.add_argument('--tune', type=Path, help='Existing v1 .car file to clone; base must match')
    parser.add_argument('--garage', type=Path, help='Existing Saved/CarPacks directory')
    parser.add_argument('--credit', help='Original author / required credit')
    parser.add_argument('--license', help='License or written permission reference')
    parser.add_argument('--source', help='Public source URL or original project reference (never fetched)')
    parser.add_argument('--authorized', action='store_true', help='I have the rights to convert and use these assets')
    parser.add_argument('--forward', choices=FORWARD, default='+Z', help='Front direction, Y up; e.g. --forward=-Z')
    parser.add_argument('--wheelbase', type=float, help='Source axle spacing; default: infer')
    parser.add_argument('--center', type=float, help='Axle midpoint along forward direction, in source units')
    parser.add_argument('--ground', type=float, help='Source Y at the road plane')
    parser.add_argument('--exclude', help='Case-insensitive part exclusion regex; --exclude= keeps every part')
    parser.add_argument('--atlas', type=int, choices=ATLASES, default=1024, help='Body atlas size in pixels')
    argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv)
    if args.sources:
        print(SOURCES)
        return 0
    if not argv:
        if not wizard(args):
            print('Cancelled. No files installed.')
            return 0
    else:
        required = ('model', 'id', 'name', 'base', 'garage', 'credit', 'license', 'source', 'authorized')
        missing = [k if k == 'model' else '--' + k for k in required if not getattr(args, k)]
        if missing:
            parser.error('Missing: ' + ', '.join(missing))
    return install(args)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        sys.exit('Import cancelled.')
    except ImportError as error:
        sys.exit(f'Missing converter or Python dependencies. Use Import-Car.cmd with the full kit: {error}')
    except (OSError, ValueError, re.error) as error:
        sys.exit(f'Import stopped: {error}')
