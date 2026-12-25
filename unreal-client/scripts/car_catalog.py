"""Browse fictional CC0 cars offline; fetch and convert one for Apex Earth."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path


REPOSITORY = 'kayquer/rally-cars-low-poly-3d-models'
REVISION = '70d382085dd75faba353426650068d952a760d0a'
SOURCE = f'https://github.com/{REPOSITORY}/blob/{REVISION}'
RAW = f'https://raw.githubusercontent.com/{REPOSITORY}/{REVISION}'
AUTHOR = 'Kayque Rotondo'
# Default fuel kg and idle RPM from Source/ApexEarthCore/Public/ApexPresets.h.
BASES = {'mini_r58_jcw': (35, 850), 'porsche_959': (48, 950),
         'bmw_2002_turbo': (36, 900), 'sentra_ser_1993': (32, 800)}
MAX_BYTES = 256 * 1024


@dataclass(frozen=True)
class Car:
    id: str
    year: str
    category: str
    drive: str
    aspiration: str
    size: int
    blob: str
    spec_size: int
    spec_blob: str
    mass_kg: int
    power_cv: int
    name: str

    @property
    def url(self):
        return f'{RAW}/models/{self.id}.glb'

    @property
    def spec_url(self):
        return f'{RAW}/specs/{self.id}.json'

    @property
    def base(self):
        if self.drive == 'AWD':
            return 'porsche_959'
        if self.drive == 'RWD':
            return 'bmw_2002_turbo'
        return 'mini_r58_jcw' if self.aspiration == 'TURBO' else 'sentra_ser_1993'

    def summary(self):
        return f'{self.id:28} {self.year} {self.category} {self.drive} {self.aspiration:5} {self.name}'


def catalog():
    cars = {}
    for line in INDEX.strip().splitlines():
        key, year, category, drive, aspiration, size, blob, spec_size, spec_blob, kg, cv, name = line.split(maxsplit=11)
        car = Car(key, year, category, drive, aspiration, int(size), blob,
                  int(spec_size), spec_blob, int(kg), int(cv), name)
        if (not re.fullmatch(r'(?:street|rally)_[a-z0-9_]{1,40}', key) or key in cars
                or not 0 < car.size <= MAX_BYTES or not re.fullmatch('[0-9a-f]{40}', blob)
                or not 0 < car.spec_size <= 4096 or not re.fullmatch('[0-9a-f]{40}', spec_blob)
                or drive not in ('FWD', 'RWD', 'AWD') or aspiration not in ('NA', 'TURBO')
                or not name.isprintable() or len(name.encode('utf-8')) > 80):
            raise ValueError(f'Invalid catalog entry: {key}')
        cars[key] = car
    return cars


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Let urllib fail rather than following a new location.


def download(car, *, spec=False):
    # The caller has already selected an exact ID from the embedded index.
    url, size = (car.spec_url, car.spec_size) if spec else (car.url, car.size)
    opener = urllib.request.build_opener(NoRedirects())
    with opener.open(url, timeout=25) as response:
        if response.status != 200 or response.url != url:
            raise ValueError('Expected the pinned HTTPS asset without redirects')
        length = response.headers.get('Content-Length')
        if length is not None and int(length) != size:
            raise ValueError('Unexpected Content-Length')
        return response.read(size + 1)


def read_local(path, suffix, size):
    if path.suffix.lower() != suffix or not path.is_file():
        raise ValueError(f'Select a local {suffix} from this release')
    with path.open('rb') as stream:
        return stream.read(size + 1)


def verify_blob(data, size, blob):
    if len(data) != size:
        raise ValueError(f'Expected exactly {size} bytes')
    # Match the Git object ID from the pinned tree, not a hash supplied by the server.
    header = f'blob {len(data)}\0'.encode('ascii')
    if hashlib.sha1(header + data, usedforsecurity=False).hexdigest() != blob:
        raise ValueError('File does not match the pinned Git blob')


def verify(car, data):
    verify_blob(data, car.size, car.blob)
    if len(data) < 28 or struct.unpack_from('<4sII', data) != (b'glTF', 2, len(data)):
        raise ValueError('Expected binary glTF 2.0')
    size, kind = struct.unpack_from('<I4s', data, 12)
    end = 20 + size
    if kind != b'JSON' or size % 4 or end + 8 > len(data):
        raise ValueError('Malformed GLB JSON chunk')
    payload, kind = struct.unpack_from('<I4s', data, end)
    if kind != b'BIN\0' or not payload or payload % 4 or end + 8 + payload != len(data):
        raise ValueError('Expected one embedded GLB binary chunk')
    model = json.loads(data[20:end].decode('utf-8'))
    if (not isinstance(model, dict) or not model.get('meshes') or not model.get('buffers')
            or any('uri' in item for group in ('buffers', 'images') for item in model.get(group, []))):
        raise ValueError('Expected self-contained meshes and embedded resources')


def number(value, low, high, label):
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError(f'Invalid physics field: {label}')
    return value


def torque_curve(watts, peak, cut, idle, notes):
    """Estimate the unsupplied shape; anchor power and peak torque separately."""
    # P = torque * RPM * pi / 30. A source peak below the torque needed
    # at the limiter cannot possibly deliver the stated power.
    k = watts * 30 / math.pi
    if type(peak) not in (int, float) or not k / cut <= peak <= min(3000, k / (idle * 1.5)):
        peak = k / (0.75 * cut)
        notes.append('Peak torque unavailable or inconsistent: estimated from power at 75% of cut RPM.')
    number(peak, 1, 3000, 'estimated torque')
    peak_rpm = round(0.75 * k / peak)
    rated = max(math.ceil(k / peak), round(0.90 * cut))
    points = [(idle, 0.55 * peak), (peak_rpm, peak)]
    # Interpolate rising power, not torque, up to the rated-power point.
    # Extra knots limit overshoot in the simulator's piecewise-linear torque interpolation.
    for step in range(1, 9):
        rpm = round(peak_rpm + (rated - peak_rpm) * step / 8)
        ratio = (rpm - peak_rpm) / (rated - peak_rpm)
        points.append((rpm, (peak_rpm * peak * (1 - ratio) + k * ratio) / rpm))
    if rated < cut:
        points.append((cut, 0.84 * k / cut))
    notes.append(f'Estimated torque shape; target {watts:g} W at {rated} RPM, peak {peak:.2f} Nm.')
    return ','.join(f'{rpm}:{value:.3f}' for rpm, value in points)


def physics(car, base, data):
    """Map only pinned, bounded generator fields into pack v1 units."""
    verify_blob(data, car.spec_size, car.spec_blob)
    doc = json.loads(data.decode('utf-8'))
    if (not isinstance(doc, dict) or doc.get('id') != car.id or doc.get('tracao') != car.drive
            or doc.get('modelo') != f'models/{car.id}.glb'):
        raise ValueError('Spec identity or drivetrain mismatch')
    p = doc.get('fisica')
    if not isinstance(p, dict) or not p:
        raise ValueError('Publisher provides no physics for this car')
    fuel, idle = BASES[base]
    notes = [f'Fictional generator data. Running mass minus {fuel} kg default fuel gives dryMassKg.']
    mass = number(p.get('massa'), 400 + fuel, 4500 + fuel, 'massa')
    if mass != car.mass_kg:
        raise ValueError('Mass differs from pinned catalog')
    fields = {'dryMassKg': mass - fuel, 'drive': car.drive, 'aspiration': car.aspiration}
    if 'cilindros' in doc:
        count = number(doc['cilindros'], 1, 16, 'cilindros')
        if not float(count).is_integer():
            raise ValueError('Expected integer cylinder count')
        fields['cylinders'] = int(count)
    elif 'V6' in doc.get('motor', ''):
        fields['cylinders'] = 6
    else:
        notes.append('Cylinder count unspecified; inherited from base.')
    if car.drive == 'AWD':
        split = number(p.get('tracaoDianteira'), 0, 1, 'tracaoDianteira')
        if not 0 < split < 1:
            raise ValueError('Invalid AWD front torque fraction')
        fields['awdFrontTorqueSplit'] = split

    dims, center = p.get('dimensoes'), p.get('centroMassa')
    if not all(isinstance(v, list) and len(v) == 3 for v in (dims, center)):
        raise ValueError('Missing dimensions or center of mass')
    length, width, height = dims
    fields.update(lengthM=number(length, 2.1, 7, 'length'), widthM=number(width, 1, 2.7, 'width'),
                  heightM=number(height, 0.7, 2.7, 'height'))
    # Generator axes: Y up, Z toward the front. Axle coordinates are signed;
    # Apex stores positive distances to the center of mass.
    z = number(center[2], -length, length, 'longitudinal CG')
    front = number(p.get('eixoDianteiro'), -length, length, 'front axle') - z
    rear = z - number(p.get('eixoTraseiro'), -length, length, 'rear axle')
    radius = number(p.get('raioRoda'), .2, .55, 'raioRoda')
    fields.update(cgHeightM=number(center[1], .22, .95, 'CG height'),
                  frontAxleDistM=number(round(front, 6), .5, 2.8, 'front CG distance'),
                  rearAxleDistM=number(round(rear, 6), .5, 2.8, 'rear CG distance'),
                  frontTrackM=number(p.get('bitolaDianteira'), .9, min(width, 2.4), 'front track'),
                  rearTrackM=number(p.get('bitolaTraseira'), .9, min(width, 2.4), 'rear track'),
                  frontWheelRadiusM=radius, rearWheelRadiusM=radius)
    if fields['frontAxleDistM'] + fields['rearAxleDistM'] >= length or center[1] >= height:
        raise ValueError('Inconsistent body dimensions')
    if 'marchas' in p:
        gears = p['marchas']
        if not isinstance(gears, list) or not 2 <= len(gears) <= 10:
            raise ValueError('Invalid gear list')
        ratios = [number(v, .2, 6, 'marchas') for v in gears]
        if any(a <= b for a, b in zip(ratios, ratios[1:])):
            raise ValueError('Expected decreasing forward gears')
        fields['gears'] = ','.join(map(str, ratios))
    else:
        notes.append('Gear ratios unspecified; inherited from base.')
    if 'diferencial' in p:
        fields['finalDrive'] = number(p['diferencial'], 1, 7, 'diferencial')
    else:
        notes.append('Final drive unspecified; inherited from base.')
    cut = number(p.get('rpmCorte'), 1800, 22000, 'rpmCorte')
    if not float(cut).is_integer():
        raise ValueError('Expected integer RPM limit')
    fields['revLimiterRpm'] = int(cut)
    fields['redlineRpm'] = min(21000, max(1800, round(.97 * cut)))
    notes.append('Redline estimated at 97% of limiter; idle inherited from base.')
    watts = number(p.get('potencia'), 1000, 2000000, 'potencia')
    if abs(watts / 735.49875 - car.power_cv) > 1:
        raise ValueError('Watts inconsistent with catalog metric horsepower')
    fields['torqueNm'] = torque_curve(watts, doc.get('torque'), int(cut), idle, notes)
    return fields, notes


def setup(car, base, fields=None, notes=()):
    lines = [f'; Fictional CC0 car by {AUTHOR}. Not factory data.',
             f'; Art reference: {car.year} {car.drive} {car.aspiration}. Unspecified settings inherit {base}.']
    if not fields:
        lines.append('; No physics sheet applied; entire simulation inherited from base.')
    lines.extend('; ' + note for note in notes)
    lines.extend(('version=1', f'id={car.id}', f'name={car.name}', f'base={base}',
                  'colors=#FFFFFF,#C01A30,#123D64,#26272A'))
    lines.extend(f'{key}={value}' for key, value in (fields or {}).items())
    return '\n'.join(lines) + '\n'


def convert(data, destination):
    # Imported only by fetch; the index and setup generator work independently.
    from convert_car import convert_car
    convert_car(data, destination)


def require_new(path):
    if path.exists() or path.is_symlink():
        raise FileExistsError(f'Refusing to overwrite {path}')


def check_garage(folder, car_id):
    for suffix in ('.car', '.mesh'):
        require_new(folder / (car_id + suffix))
    if not folder.exists():
        return
    # The scanner uses id=, not the filename. A renamed tune can still conflict.
    for pack in folder.iterdir():
        if pack.suffix.lower() != '.car' or pack.is_symlink() or not pack.is_file():
            continue
        with pack.open('rb') as stream:
            text = stream.read(32769)
        if len(text) <= 32768:
            for line in text.removeprefix(b'\xef\xbb\xbf').splitlines():
                key, _, value = line.partition(b'=')
                if key.strip() == b'id' and value.strip() == car_id.encode('ascii'):
                    raise FileExistsError(f'Car ID {car_id} already appears in {pack}')


def stage(car, output, base, local=None, *, setup_only=False, install=None, spec_file=None, no_spec=False):
    target = output / car.id
    require_new(target)
    if output.is_symlink() or (output.exists() and not output.is_dir()):
        raise ValueError('Choose a non-symlink output directory')
    if install is not None:
        if install.is_symlink() or install.resolve().is_relative_to(target.resolve()):
            raise ValueError('Choose a separate, non-symlink CarPacks directory')
        check_garage(install, car.id)
    metadata = {
        'id': car.id, 'name': car.name, 'fictional_year': int(car.year), 'class': car.category,
        'credit': f'{car.name} by {AUTHOR} — Rally Cars Low Poly 3D Models (CC0 1.0)',
        'license': 'CC0-1.0', 'license_url': f'{SOURCE}/LICENSE', 'revision': REVISION,
        'catalog': f'{SOURCE}/catalog.json', 'asset_url': car.url, 'git_blob': car.blob,
        'simulation_base': base, 'model_staged': not setup_only, 'mesh_converted': False,
    }
    sheet, fields, notes = None, {}, []
    # Local GLB and setup-only modes never cause implicit network requests.
    if spec_file is not None or (not no_spec and local is None and not setup_only):
        try:
            sheet = (read_local(spec_file, '.json', car.spec_size) if spec_file is not None
                     else download(car, spec=True))
            fields, notes = physics(car, base, sheet)
        except (ValueError, OSError, HTTPException) as error:
            raise ValueError(f'Cannot apply {car.id} physics: {error}. '
                             'Use --no-spec instead for an inherited tune.') from error
        metadata['spec'] = {'url': car.spec_url, 'git_blob': car.spec_blob, 'bytes': len(sheet),
                            'sha256': hashlib.sha256(sheet).hexdigest(), 'notes': notes}
    else:
        print('No physics sheet: all simulation settings inherited from', base)
    metadata['physics_source'] = 'publisher + estimates' if fields else 'inherited'
    if not setup_only:
        data = download(car) if local is None else read_local(local, '.glb', car.size)
        verify(car, data)
        metadata.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())

    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output) as temp:
        folder = Path(temp)
        if sheet is not None:
            (folder / f'{car.id}.json').write_bytes(sheet)
        if not setup_only:
            (folder / f'{car.id}.glb').write_bytes(data)
            # A failed conversion must never leave a partial sidecar in a garage.
            with tempfile.TemporaryDirectory(dir=folder) as work:
                mesh = Path(work) / f'{car.id}.mesh'
                try:
                    convert(data, mesh)
                except (ImportError, ValueError) as error:
                    metadata['manual_import_reason'] = str(error)
                else:
                    mesh.rename(folder / mesh.name)
                    metadata['mesh_converted'] = True
        (folder / 'provenance.json').write_text(
            json.dumps(metadata, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        (folder / f'{car.id}.car').write_text(setup(car, base, fields, notes), encoding='utf-8')
        folder.rename(target)
    print(f'Staged {target}')
    if 'manual_import_reason' in metadata:
        print(f"Manual import required: {metadata['manual_import_reason']}. "
              'Nothing installed; see docs/CarCatalog.md.', file=sys.stderr)
        return False
    if install is not None:
        install.mkdir(parents=True, exist_ok=True)
        # Publish the tune last: only .car files make entries visible in the garage.
        suffixes = ('.car',) if setup_only else ('.mesh', '.car')
        for suffix in suffixes:
            name = car.id + suffix
            payload = (target / name).read_bytes()
            with (install / name).open('xb') as dest:
                dest.write(payload)
        print(f'Installed {car.id} in {install}; restart Apex Earth.')
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    listing = commands.add_parser('list', aliases=['search'], help='Offline; all search terms must match')
    listing.add_argument('terms', nargs='*', help='ID, body, year, C1–C7, drive, aspiration or name')
    fetch = commands.add_parser('fetch', help='Stage one pinned GLB and an editable setup', allow_abbrev=False)
    fetch.add_argument('id', help='One exact ID from list')
    fetch.add_argument('--out', required=True, type=Path, help='Parent of the new <id> directory')
    fetch.add_argument('--install', type=Path, help='Also copy runtime files to this CarPacks directory')
    fetch.add_argument('--base', choices=BASES, help='Override the suggested simulation preset')
    mode = fetch.add_mutually_exclusive_group()
    mode.add_argument('--from-file', type=Path, help='Offline: verify a local copy of the selected GLB')
    mode.add_argument('--setup-only', action='store_true', help='Offline: skip the model entirely')
    spec = fetch.add_mutually_exclusive_group()
    spec.add_argument('--spec-file', type=Path, help='Use the matching pinned publisher JSON from disk')
    spec.add_argument('--no-spec', action='store_true', help='Skip the physics sheet and inherit the entire base tune')
    args = parser.parse_args(argv)
    cars = catalog()
    if args.command != 'fetch':
        matches = [car.summary() for car in cars.values()
                   if all(term.casefold() in car.summary().casefold() for term in args.terms)]
        print(f'{len(matches)} fictional CC0 cars by {AUTHOR} | ID, year, class, drive, aspiration, name')
        for row in matches:
            print(row)
        return
    if args.id not in cars:
        parser.error('Unknown car ID; use list to choose one exact ID')
    car = cars[args.id]
    if not stage(car, args.out, args.base or car.base, args.from_file, setup_only=args.setup_only,
                 install=args.install, spec_file=args.spec_file, no_spec=args.no_spec):
        return 1
    return 0


# CC0 metadata snapshot from catalog.json plus size and object ID from the same Git tree.
# id year class drive aspiration GLB_size GLB_blob spec_size spec_blob kg metric_hp display_name
INDEX = """
street_hatchback_bombom 1974 C1 FWD NA 162124 85e7ae6661d5566fde4b8d239f30935ef764daed 2422 c74811d87217de86df6f7594377e5d5c809953b1 820 61 Nimbo Bombom 1.3
street_coupe_dengo 1977 C1 FWD NA 170872 d2faefecf134badfe77ee64c772e2928ca9499ae 2459 3e40aa8280d5296b13e8574761ddc7df82148a91 920 80 Castrel Dengo 1.6
street_wagon_rapadura 1982 C1 FWD NA 173032 06b58f934f1de832047ad47d790ff4d984324e60 2470 f326d4758af5c4618885dae548390001c5e2b5b5 960 75 Castrel Rapadura 1.6
rally_hatchback_xodo 1991 C1 FWD NA 170072 327e7a3041670fe3c9da05e202ac1eaaa2f4a1fa 2273 5040ee8144556ba649a363327e8211fc48077998 930 87 Xodó 1.0
street_hatchback_cocada 1992 C1 FWD NA 159408 0654fc55267f8e6af6737ab7bdf8bb5be59e3e9f 2440 3b6f87fc8a51d8215e709cea1f4803131003b064 800 58 Nimbo Cocada 1.0
rally_hatchback_miudo 1993 C1 FWD NA 172300 8f0eda3412dc633ff56cd0b25b774ededf0cc0b9 2263 2e606062594782ec4a78b37e7480922c539c35d5 1000 95 Miúdo 1.4
rally_wagon_pipoca 1994 C1 FWD NA 201096 fa883692f3491b0ae32f86532f7203e5f5dd6a39 2600 284f220e3cec870f66aa94fa56e8fe472bf1e981 1070 98 Pipoca 1.3
rally_pickup_cuscuz 1996 C1 FWD NA 178020 74a2546cca7f84bf5821f77136061b7f47743922 2533 bb7bf89405f1ba63c8a38aa48cadf4efe4a2f4f4 990 97 Cuscuz 1.4
street_minivan_pudim 1996 C1 FWD NA 164272 cd2a320810d3a030fd6b54cf0e22c8b4ec63c6d5 2494 1362e7ba3a567a9e54679864a3c611aa4ad4c28b 1120 100 Ardena Pudim 1.6
street_hatchback_pirulito 1997 C1 FWD NA 167532 1533bc62d7995fa44e1b9a5640d982772fe2d39e 2493 3d811f33a4a0720f065fca50991b676bbcc7f4d8 880 60 Castrel Pirulito 1.0
rally_van_cafune 1998 C1 FWD NA 186880 b16ebe52410331f74bcb12bca06fc3db47a6f2ca 2457 d793ce1676e01f581c285ebe44e0258e2a0fd857 990 98 Cafuné 1.0
street_hatchback_brigadeiro 1999 C1 FWD NA 165840 42cdf5a04a081337c14ad78ef7361b2980464aca 2508 bdd15ac12fc319b522f61c4d3c491600a99ad49f 1180 106 Castrel Brigadeiro 1.8
rally_sedan_quindim 1999 C1 FWD NA 200260 21925d00a4f7c2589b4a84d91c8427f26d02ce20 2583 939ef6bc5fabfbc527aad2a2b8637077ae285c58 1090 101 Quindim 1.6
rally_convertible_canjica 2001 C1 FWD NA 155492 0406a12653e695e392df588717ac2c987c23d430 2510 cbe01e77ad447c06df8f5c985eee86330486844b 1000 96 Canjica 1.6
street_hatchback_jujuba 2002 C1 FWD NA 165240 532e412da34e896e2a9a3453430006dfeae18d28 2511 de0a1ce02c49168e2360d908ae7e259fc72fa226 900 65 Castrel Jujuba 1.0
rally_minivan_pacoca 2002 C1 FWD NA 184004 d806182f4a3fdfae6f969f547d0955a5bfd9445b 2296 61c8b1eacc352a9f55216c4f2b2898c39d3f2024 1070 97 Paçoca 1.4
rally_hatchback_guri 2003 C1 FWD NA 177436 6c1fd5b1dca4f79e0ff29d853de84ba1627a5ad3 2264 6867e610ee84d8c35bc8d8e57b0628e6daac69ed 1020 96 Guri 1.4
rally_suv_pamonha 2007 C1 FWD NA 220476 16187d2cf23e27a195eb75925ba990e731aaa7c7 2611 431c0aeb591b71bb1b9c9389a9e2675bf34e1282 1130 107 Pamonha 1.6
rally_hatchback_chuchu 2008 C1 FWD NA 192652 da048b317f6d9279babe25870181c865295935b5 2332 5e0a83cd41f4ceb0e0f78753b8dba52fa5e3e781 1080 102 Chuchu 1.6
street_hatchback_fosforo 1983 C2 FWD NA 160560 452f6c73bd2ed9088d69f40968dffe3330bd6887 2468 903d3b43f4740c11a8c6594f8e0829310e54f846 950 100 Castrel Fósforo 16
street_hatchback_rastilho 1984 C2 FWD NA 164040 15d261d3b68eeda1f70ceb6c667bd107fa555178 2453 deed4b4719ddd2df8a03710d9e22c2601f8084b6 940 100 Vortan Rastilho 18
street_hatchback_lampejo 1991 C2 FWD NA 158952 6ae6508d22e1d9a20a384f2d4c85b26325472a42 2493 5cee61b05fe0d3da7a4a001d1719198f13038d44 1150 124 Vortan Lampejo 20
rally_hatchback_fagulha 1992 C2 FWD NA 192856 2eddff7cf4c87892fe11803ead913bf59c9d4833 2320 e09f91fb88ec80a8ca23af83f15d333dc020c4ca 950 116 Fagulha 20
rally_convertible_pirilampo 1993 C2 FWD NA 159864 c857a5d6e011ef52dbbf3ca9b35abe5494eefb91 2559 f1337bdcd49025b48b4a92c856dd98e69b51f7d3 1000 118 Pirilampo 18
rally_hatchback_faisca 1994 C2 FWD NA 199804 729954de32a1231568418dd466f71227a9814a65 2310 e1ce8b73f7d5f52c863ccd432ef5cfd4186bb870 1000 120 Faísca KC
rally_coupe_chispa 1995 C2 FWD NA 182368 d5b5e054886be6c6af8579a8dc48e017b3a1ed1c 2600 957c32337802bd2ba97bae23366bef26e78c1dad 980 113 Chispa 18
rally_hatchback_centelha 1997 C2 FWD NA 203812 7a94dee881bff6afc8eb66fd914c55d591a15d19 2345 d45c2e0ec6276cf4b19e8ef80e70917ecf3f96fc 1030 122 Centelha 2.0
street_hatchback_polvora 1998 C2 FWD TURBO 166532 d6ae51e6cab9b00e461a51385ad9c068c56a7dd4 2499 fdf2160d7a479981851d94ddab66fdd161c65d51 1230 126 Vortan Pólvora 18
rally_pickup_isqueiro 1999 C2 FWD NA 189700 c6aa836934e81b16419814d29aff2ce8c7f7ca76 2598 184d085c12b1d212ce10d3d925de664bedcedde8 1050 126 Isqueiro 18
rally_sedan_pavio 2000 C2 FWD NA 203896 1b949a7f97f84348a0f881216e1c0b172cd74acb 2607 115c2d6e2340aeb6c66edc6ea485e856c58d9396 1000 118 Pavio 2.0
rally_wagon_estopim 2002 C2 FWD NA 217892 b2a252341359ac49adb76c492383fbcf2b7fd6fa 2653 5a593d27bbb2302bfa171f6d2e02cad6ae32a082 1050 124 Estopim 1.8
rally_minivan_tocha 2003 C2 FWD NA 217284 a21068df805f5537c410ad895284525895f31de4 2648 a7c625640799444b72c56eab5485f48f28f3169b 1080 128 Tocha 20
rally_hatchback_labareda 2004 C2 FWD NA 204392 9174626e29012e56e7d46ff61505ae4606cad971 2334 0d51e14e939d04af8535b5f504a60e6774ec12f4 1050 126 Labareda 2.0
rally_hatchback_rojao 2009 C2 FWD NA 209096 93e150c38f7b3cf5deb6ee90706c121e13e96b92 2363 e9d224c68fc2da177d178c849cb821c17bf67e08 1060 129 Rojão 2.0
rally_coupe_brasa 1986 C3 RWD NA 195024 f7bd416a9462940ded12636cf649db203c5876db 2271 a30e47c6d8d0509d6162be211d088fd74862c79a 1050 170 Brasa 24
rally_coupe_braseiro 1990 C3 RWD NA 180316 4029d9956668318a3fe87d5172a18496c32bd1df 2309 a7560fa744bf1104b528137bd867242719d118da 1020 162 Braseiro 25
rally_pickup_ticao 1993 C3 RWD NA 181264 7e0d865aa817fd4ad8d26eedef0b23dc59bc00ca 2557 6d8d0150ccec569712698a5cd9105c9968ad5d1c 1180 187 Tição 30
rally_hatchback_caldeira 1995 C3 RWD NA 178116 4e15189e7943b36c2e2ca9ea367d31057bb27998 2513 2c353a5115bbcc7b95d72940e4b6f73fd22a9e3b 1000 167 Caldeira 28
rally_wagon_forja 1996 C3 RWD NA 208660 a5d71611673682f9f87573e1ff268a70c54bbbc3 2568 6672530067ece35a437d3ba3463f46eeabbc1cce 1160 176 Forja 26
rally_convertible_fornalha 1998 C3 RWD NA 158128 f83cd28f81dfa21b249e9f8e1cf5ed284493ce6a 2506 9de20ceaba26f350105a18e0bf1c18f530d55bf3 1030 172 Fornalha 28
rally_van_borralho 2000 C3 RWD NA 193960 90a9dcbb79d4108a0e42e5fae2f54d03172274a7 2484 e237e8389a7a895dc63291cf930cb75739ff9b74 1120 183 Borralho 30
rally_sedan_candeia 2003 C3 RWD NA 217552 9f30c4951e4a9ae728d0f5874e15873dce478ca4 2309 5468b2c3bb74fb3b41033c925c574f738d002ff4 1130 184 Candeia 30
rally_coupe_lampiao 2005 C3 RWD NA 181428 6d88dc5aa289e0a2994a6526d6a81fbbda51a5f6 2274 b4e3204d41248b1be942e7acdd44b7af9be17732 1150 188 Lampião 32
rally_suv_rescaldo 2006 C3 RWD NA 215404 5d94a9960a3f0db291a8e402cf692ff7b105c346 2575 d327e5b3ce38a709058f4121a53bb189415fbf02 1120 184 Rescaldo 32
rally_coupe_fogareiro 2007 C3 RWD NA 188056 16d7183f48222471a3c9d22336760490417d2f6d 2308 5cd81604d66914be6919cc2d053dd7fa1f3e5c22 1130 185 Fogareiro 35
rally_sedan_relampago 1991 C4 AWD TURBO 215520 bc79f33bdfd9beeb7a6dfdc66a2d2b5744a5fd25 2250 673d9468bf8faca61bde4f0610396f9e3405c4b1 1240 190 Relâmpago 20
rally_sedan_trovao 1992 C4 AWD TURBO 223012 00b8dce75933e4adac8e4d98b8c4e912c07c9bad 2242 d478b122eadca671099c85b9f587165e56a465ca 1300 204 Trovão 4T
rally_wagon_trovoada 1993 C4 AWD TURBO 206908 853b15d5f25cc17c4aa031a3630f060d44515a8f 2228 2464a5fe146292d644806382115c0b22d82fa1db 1290 199 Trovoada 22
rally_coupe_temporal 1997 C4 AWD TURBO 210604 d560e2a39482407f8706e71574734b8266d05ab5 2509 9681311868725a46ded2160de4283fcea7ae6348 1270 203 Temporal 20
rally_pickup_granizo 1998 C4 AWD TURBO 229204 32a8c5b89e9136eb8aa2b2bfda0f270f86831a59 2565 773f75bc057e2d7060048d5c9357729d66f9b40b 1440 220 Granizo 22
rally_convertible_rajada 1999 C4 AWD TURBO 177568 7fc420b6ff5a449a015725a1428a20102a111ce0 2453 2e34675fa3b17ad6657651b35c95e2a196c674be 1250 200 Rajada 20
rally_wagon_tormenta 2002 C4 AWD TURBO 220840 ff71f8ee91976ae26519573cf7485e01e403c467 2242 0ff5bea01ab6afb5ca7eee8b8d85cd8e9cd20878 1390 215 Tormenta 25
rally_minivan_aguaceiro 2003 C4 AWD TURBO 219732 686a8ede3eabd0885a956a25a5f288ccbfa9cd74 2546 1ee389b003cc602141003e25b9c1900917d7041a 1440 216 Aguaceiro 20
rally_suv_borrasca 2004 C4 AWD TURBO 228312 3283cf6b231e18be6a83a2ee23e8e5a6802043db 2530 c2aaa1756bce9ecca34371775db880b404516aff 1520 229 Borrasca 20
rally_hatchback_corisco 2007 C4 AWD TURBO 202732 f3234a76c9de64d1c7311b912c8e4eef0690163d 2210 31991e121e218c10f4f23c928b355b12a2a7dbc9 1270 203 Corisco 20
rally_van_chuvarada 2008 C4 AWD TURBO 208656 230a18ce39d504e5aadd8028eed0c27df46d9ae0 2400 a0772f674a8949ceaededac10c9797f3ccf7a0e3 1470 220 Chuvarada 25
rally_hatchback_quartzo 1992 C5 AWD TURBO 192600 abb7d5af3b9912bf2bb8d5f39e7d2132eab2cf36 2227 feb011885993acc1d6f4c730f85a639b01d95ccb 1090 218 Quartzo 16
rally_coupe_basalto 1995 C5 AWD TURBO 182052 1eaf9ccb6cd344172c6545174b781b6b63e5f223 2506 4e61b3883c2118c5b7261bf8eee0331326c00fe3 1130 233 Basalto 16
rally_sedan_granito 1997 C5 AWD TURBO 224024 1b6a69e1aaa48135a2a906f395fd35d85b03ee76 2526 b2a86a3dfcaa8d9553c7042719c2ba4acf3a0824 1230 224 Granito 16
rally_minivan_malaquita 1999 C5 AWD TURBO 219580 18d94090f550de097a208e7d0ff1386cb48119a5 2571 b9a00af89e68ed4bbec91b45f62f95a1dbe37825 1270 238 Malaquita 16
rally_hatchback_turmalina 2000 C5 AWD TURBO 202020 6f0d9bbdf087416e8909b3cb9fccfcae541744fe 2252 495b19154a9dfa176a89f528b17c8bb87070410c 1120 233 Turmalina 16
rally_wagon_jaspe 2001 C5 AWD TURBO 223420 fdded544ed417c88528c57bb9453f31ea124f718 2528 07c5cf1bc7d502669e2346ef6b9733968f692a97 1290 228 Jaspe 16
rally_pickup_obsidiana 2003 C5 AWD TURBO 205920 e800ee2c310264205c4efaf257316b7c424aed41 2508 477d7ce625b0c2caaca4fbcf0cbe766c31006312 1200 239 Obsidiana 16
rally_hatchback_agata 2004 C5 AWD TURBO 192380 05695270b3e0208f933b0099c9b6b72650561356 2220 93a1b7076d684e4c0a6d103ff2b4f72be6896605 1150 239 Ágata 16
rally_suv_citrino 2006 C5 AWD TURBO 224372 6488e95b31f3333c9c591665289743b9a8f74b2e 2543 8972df547baa1760d307ce1609d44c266aa79f0f 1270 242 Citrino 16
rally_hatchback_turquesa 2008 C5 AWD TURBO 235396 1173cd9fe3cf216c8d3cc15db3743c3bebbb89cc 322 10dc79b480912ee49dfd3fbed79cbb3b9d6409da 1150 228 Turquesa R5
rally_hatchback_ametista 2009 C5 AWD TURBO 207688 d97cfb4c571e616da524bda204479a57e553de21 2259 2cacc80a64842e76abd73def13abaa0ba394e995 1170 238 Ametista 16
rally_hatchback_vendaval 1985 C6 AWD TURBO 207892 29e2c791876bed34edd42fcd1d5594d51390e92f 2258 3523e51364d9a01ea428bb6e8e213427bdbeefa3 1100 306 Vendaval B
rally_hatchback_ventania 1991 C6 AWD TURBO 204480 2ed1b87186e4008e43808d272ed2d441b250d9c0 2255 8fcdc85896e74e04a248e545aa859b93932539b6 1030 301 Ventania 21
rally_van_lestada 1993 C6 AWD TURBO 203496 4cbc73ec538bee0696957da949f9ae0382eb8bfe 2429 026ae6a338af8cf7d10f1627f3beda4b203b523c 1250 344 Lestada 22
rally_coupe_redemoinho 1994 C6 AWD TURBO 197656 83aeedfc526d1e8a8617ed6335d77f51f99b899b 2519 f577d7a1e4fb0511413242f2dc1ec6bb72ebe8af 1080 330 Redemoinho 22
rally_sedan_minuano 1996 C6 AWD TURBO 226656 ad091983bd7ec2b169dec5e78f30cc55ad235145 2525 48a7eb02213d6e7c67786d8d9cdf57250a71b2ab 1180 316 Minuano 23
rally_hatchback_lufada 1999 C6 AWD TURBO 203088 fdcff73e6eb577546cbc921a562cef79da99bc0b 2215 cfccc3c9d6f80a863e1a0c5b91ac87c5a9a2f750 1060 318 Lufada 24
rally_minivan_rabanada 2001 C6 AWD TURBO 222236 33d8b3ab67860782c5bd1b404eb9d0f49833c4fe 2580 aebf79b11d0a4400709c00a7413ba265582e00e5 1220 341 Rabanada 24
rally_convertible_procela 2003 C6 AWD TURBO 183972 5ae3e7f2903d8c37ac7c57d7b6fba40e134ec7b3 2484 f5604a2e0594e3edb188e90324fb3c4077b83db4 1200 337 Procela 25
rally_hatchback_rebojo 2005 C6 AWD TURBO 208984 53bd7a38a391c0c1efe33211f15cc8e1c2274a71 2202 d2bb7c71a0a9356d39e537de7afe35a1ea6f9088 1100 309 Rebojo 26
rally_suv_aracati 2008 C6 AWD TURBO 225836 43e6d7c8cebd8d89203a6c9927979be67ade2d4b 2570 78b1314d71fc08954fddcc6094664e43271531d9 1210 337 Aracati 25
rally_hatchback_terral 2010 C6 AWD TURBO 211044 78fc98f8f6fd04db01174641b6a988d3c50f0a8c 2249 21aa14ae3c8336af47f16fcde38ee385b277e17b 1190 325 Terral 27
rally_van_lajedo 1990 C7 AWD TURBO 212228 950ed55f7f117d00c52dad6342691748921c1eef 2574 146dfb85a59aef5df8ac64d789a7f51408ba00e5 2000 275 Lajedo 32
rally_convertible_atoleiro 1992 C7 AWD TURBO 156948 057a372840505b5a0bba66ad1fc8095f5bb237b5 2577 bda0ffaba30277cbbbfa5fabe868e72f80ae93d7 1630 238 Atoleiro 31
rally_pickup_jararaca 1995 C7 AWD TURBO 192000 7370c98e115b47ae18560e90d43505e17c9c7ddd 2445 b9f79647b5c0243b8d4487d35c0a3d9fd361c1d6 1900 283 Jararaca 30
rally_hatchback_baixio 1996 C7 AWD TURBO 210532 970c93baa0eac47cb1637a74de11b38cd401623d 2607 94cf814ea491e1a908c22b8626a28f09e0fffa9c 1680 246 Baixio 28
rally_suv_boqueirao 1997 C7 AWD TURBO 220672 ff5a53d131c904ac11a7094cbac9fcd48931e143 2360 a13fcb59d89ab6d567b9d7e081c68622a0ce89ea 1860 279 Boqueirão 34
rally_wagon_chapada 1998 C7 AWD TURBO 233664 fd066373383c96ee34422fc0f75f45bebd6d5922 2675 ffdfa0ce11e162f0f199dca12bc6f02966260a73 2030 296 Chapada 33
rally_pickup_grota 2001 C7 AWD TURBO 221776 f2fc840dd4116b64c593030c372a5e808361add7 2474 deb69d8b19092db84b526213c4c010e87ee6ed25 2030 280 Grota 35
rally_minivan_vereda 2004 C7 AWD TURBO 217564 965b657cdfd224469eadec851c140ff894180ced 2680 c89dfd78524fdc944863cf7454729b695361db2a 1810 259 Vereda 30
rally_suv_caatinga 2005 C7 AWD TURBO 229336 36d2cf6ac8f96b9ef69d6738769e31ee2537efdd 2393 a2c76f36a8d0bb52306c9668abb2a3f50f62c041 1900 265 Caatinga 36
rally_pickup_tabuleiro 2008 C7 AWD TURBO 217732 852a23739660c0cd817de45ef3aab248d2d8770f 2499 d6c544bc61166359a06f5d7cffe328e6a26a231b 2050 286 Tabuleiro 37
rally_coupe_serrote 2009 C7 AWD TURBO 197736 3eff5ab21ce8d529d57af99044d85fc19556ab2e 2608 9146a005e107c51cc9b84c015a36b5e4d442b5c9 1750 267 Serrote 32
"""


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, HTTPException) as error:
        sys.exit(f'Car catalog: {error}')
