"""Restore missing CC0 scans, or check the bundled originals offline with --check."""

import argparse
import hashlib
import json
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path


DEST = Path(__file__).resolve().parents[1] / 'Art' / 'Surfaces'
# Pin individual original JPEGs, not the archives (which also contain DCC files).
# See docs/Surfaces.md for provenance, physical dimensions and licensing.
SCANS = {
    'Asphalt': ('Asphalt020L_4K-JPG', {
        'Color': '5f770fc8e3f9d8bba70f4981b37e81fc5448f7ac6c0e8254dac34fb232e42f90',
        'NormalDX': '9e3a918bd236c754ce1001c2f04e41083cf3e882a43d916600a701dd0e8bc43e',
        'Roughness': '75364db36f966715d800dbda4ad78a1d8aae114ea7d2350a380a30520bb7722e',
    }),
    'Concrete': ('Concrete045_2K-JPG', {
        'Color': 'd1b2d246cb935b0a87c391587a41c7158478f32196ce56b3a92a1cbb377f9868',
        'NormalDX': '71b9f64ef9d65a6e836dfac2104a71d4fdc2d97576a8083309e5c240141cdcdd',
        'Roughness': 'e9362059a7427467135b989f0beb1938213730947e68764b5bd55b9b50d8420a',
    }),
}


def verify(data, expected, label):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f'Unexpected SHA-256: {label}; check source before replacing it.')


def restore(archive, missing):
    url = f'https://ambientcg.com/get?file={archive}.zip'
    print(f'Fetching {url}', flush=True)
    with tempfile.TemporaryFile() as tmp:
        with urllib.request.urlopen(url, timeout=90) as response:
            if not response.url.startswith('https://') or response.read(4) != b'PK\x03\x04':
                raise ValueError(f'Expected an HTTPS zip download: {url}')
            tmp.write(b'PK\x03\x04')
            while chunk := response.read(1024 * 1024):
                if tmp.tell() + len(chunk) > 160_000_000:
                    raise ValueError('Archive exceeds expected size.')
                tmp.write(chunk)
        # Never extract paths or execute the .blend or other files from the zip.
        with zipfile.ZipFile(tmp) as bundle:
            for member, destination, digest in missing:
                info = bundle.getinfo(member)
                if info.file_size > 45_000_000:
                    raise ValueError(f'Unexpected image size: {member}')
                data = bundle.read(info)
                verify(data, digest, member)
                destination.parent.mkdir(parents=True, exist_ok=True)
                with destination.open('xb') as out:
                    out.write(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Offline verification only')
    options = parser.parse_args()
    # Kit manifests cover only the known six basenames. They can never supply URLs,
    # file paths, or master restoration hashes. The artist pins above remain authoritative.
    manifest = DEST / 'profile.json'
    if manifest.is_file():
        info = json.loads(manifest.read_text(encoding='utf-8'))
        profile, hashes = info['profile'], info['sha256']
        if profile not in ('full', 'compact', 'balanced', 'small', 'lite'):
            raise ValueError('Unknown surface profile')
        names = {f'T_{s}_{c}.jpg' for s, (_, cs) in SCANS.items() for c in cs}
        if profile == 'lite' and not hashes and not any((DEST / f).exists() for f in names):
            if options.check:
                print('OK: Lite procedural fallback (no scan required)')
                return
        elif profile in ('compact', 'balanced', 'small'):
            if set(hashes) != names:
                raise ValueError('Incomplete surface manifest. Extract the same kit into a fresh directory.')
            for name in sorted(names):
                verify((DEST / name).read_bytes(), hashes[name], name)
            print(f'OK: {profile} (six derived scans). Restore from the same kit, not from Full.')
            return
    for surface, (archive, channels) in SCANS.items():
        missing = []
        for channel, digest in channels.items():
            path = DEST / f'T_{surface}_{channel}.jpg'
            if path.is_file():
                verify(path.read_bytes(), digest, path)
            elif options.check:
                raise FileNotFoundError(f'Missing image: {path}')
            else:
                missing.append((f'{archive}_{channel}.jpg', path, digest))
        if missing:
            restore(archive, missing)
        print(f'OK: {surface} ({len(channels)} original ambientCG JPEGs)')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
        sys.exit(f'Surface verification failed: {error}')
