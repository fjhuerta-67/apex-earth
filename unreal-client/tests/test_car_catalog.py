"""Offline tests of the CC0 index, one-file transport and opt-in installation."""

import contextlib
from dataclasses import replace
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import car_catalog as cc


def glb(external=False):
    doc = {'asset': {'version': '2.0'}, 'meshes': [{}], 'buffers': [{'byteLength': 4}]}
    if external:
        doc['images'] = [{'uri': '../elsewhere.png'}]
    text = json.dumps(doc).encode('ascii')
    text += b' ' * (-len(text) % 4)
    return (struct.pack('<4sIIII', b'glTF', 2, len(text) + 32, len(text), 0x4e4f534a)
            + text + struct.pack('<I4sI', 4, b'BIN\0', 0))


def pin(car, data):
    digest = hashlib.sha1(f'blob {len(data)}\0'.encode() + data, usedforsecurity=False).hexdigest()
    return replace(car, size=len(data), blob=digest)


def sheet(car):
    # Compact offline fixture based on the publisher's Bombom field names and units.
    return {'id': car.id, 'modelo': f'models/{car.id}.glb', 'tracao': car.drive,
            'torque': 98, 'cilindros': 4, 'fisica': {
                'massa': car.mass_kg, 'dimensoes': [3.64, 1.55, 1.36], 'centroMassa': [0, 0.4, 0.1],
                'eixoDianteiro': 1.12, 'eixoTraseiro': -1.12, 'bitolaDianteira': 1.395,
                'bitolaTraseira': 1.375, 'raioRoda': 0.28, 'potencia': 45000,
                'marchas': [3.58, 2.24, 1.46, 1.03], 'diferencial': 4.07, 'rpmCorte': 6000}}


def pin_sheet(car, doc):
    data = json.dumps(doc).encode('utf-8')
    pinned = pin(car, data)
    return replace(car, spec_blob=pinned.blob, spec_size=pinned.size), data


class CatalogTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / 'sources'
        self.garage = Path(tmp.name) / 'CarPacks'
        self.cars = cc.catalog()
        self.car = pin(self.cars['street_hatchback_bombom'], glb())
        # A test failure must never issue a real request.
        network = mock.patch.object(cc.urllib.request, 'build_opener', side_effect=AssertionError)
        self.opener = network.start()
        self.addCleanup(network.stop)
        self.stdout = io.StringIO()
        context = contextlib.redirect_stdout(self.stdout)
        context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def test_offline_index_and_setups(self):
        self.assertEqual(len(self.cars), 89)
        self.assertEqual(sum(key.startswith('street_') for key in self.cars), 12)
        self.assertEqual({car.base for car in self.cars.values()}, set(cc.BASES))
        for key, car in self.cars.items():
            self.assertRegex(key, r'^[a-z0-9_]{1,48}$')
            self.assertNotIn(key, cc.BASES)
            self.assertEqual(car.url, f'{cc.RAW}/models/{key}.glb')
            self.assertEqual(car.spec_url, f'{cc.RAW}/specs/{key}.json')
            self.assertLessEqual(car.spec_size, 4096)
            self.assertLessEqual(car.size, cc.MAX_BYTES)
            text = cc.setup(car, car.base)
            fields = dict(line.split('=', 1) for line in text.splitlines() if not line.startswith(';'))
            self.assertEqual(set(fields), {'version', 'name', 'id', 'base', 'colors'})
            self.assertEqual(fields['version'], '1')
            self.assertEqual(fields['id'], key)
            self.assertTrue(fields['colors'].startswith('#FFFFFF,'))
        cc.main(['search', 'STREET', '1974', 'bomBom'])
        self.assertIn('1 fictional CC0', self.stdout.getvalue())
        self.assertIn(self.car.id, self.stdout.getvalue())

    def test_reject_unknown_id_before_network_or_output(self):
        for key in ('../../foo', 'https://example.org/model.glb', '*', self.car.id + '.glb'):
            with self.subTest(key=key), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                cc.main(['fetch', key, '--out', str(self.out)])
        self.assertFalse(self.out.exists())

    def test_one_fixed_url_no_redirects_and_bounded_read(self):
        self.opener.side_effect = None
        transport = self.opener.return_value
        response = transport.open.return_value.__enter__.return_value
        response.status, response.url, response.headers = 200, self.car.url, {}
        response.read.return_value = glb()
        self.assertEqual(cc.download(self.car), glb())
        transport.open.assert_called_once_with(self.car.url, timeout=25)
        response.read.assert_called_once_with(self.car.size + 1)
        self.assertIsInstance(self.opener.call_args.args[0], cc.NoRedirects)
        self.assertIsNone(cc.NoRedirects().redirect_request(None, None, 302, '', {}, 'https://example.org'))
        response.url = 'https://example.org/other.glb'
        with self.assertRaises(ValueError):
            cc.download(self.car)
        response.url, response.headers = self.car.url, {'Content-Length': str(self.car.size + 1)}
        with self.assertRaises(ValueError):
            cc.download(self.car)
        self.assertEqual(response.read.call_count, 1)

    def test_invalid_bytes_do_not_reach_converter(self):
        for bad in (glb()[:-1], glb() + b'!', glb()[:-1] + b'!'):
            with self.assertRaises(ValueError):
                cc.verify(self.car, bad)
        for invalid in (b'bad', glb(True), b'GLB!' + glb()[4:]):
            with self.assertRaises(ValueError):
                cc.verify(pin(self.car, invalid), invalid)
        local = self.out.parent / 'invalid.glb'
        local.write_bytes(glb())
        with self.assertRaises(ValueError):
            cc.stage(self.cars[self.car.id], self.out, self.car.base, local, install=self.garage)
        self.assertFalse(self.out.exists())
        self.assertFalse(self.garage.exists())

    def test_setup_only_and_no_overwrites(self):
        args = ['fetch', self.car.id, '--out', str(self.out), '--setup-only', '--base', 'mini_r58_jcw']
        self.assertEqual(cc.main(args), 0)
        folder = self.out / self.car.id
        self.assertEqual({p.name for p in folder.iterdir()}, {self.car.id + '.car', 'provenance.json'})
        self.assertIn('base=mini_r58_jcw', (folder / (self.car.id + '.car')).read_text(encoding='utf-8'))
        with self.assertRaises(FileExistsError):
            cc.main(args)
        self.garage.mkdir()
        conflict = self.garage / (self.car.id + '.mesh')
        conflict.write_bytes(b'existing')
        with self.assertRaises(FileExistsError):
            cc.stage(self.car, self.out.parent / 'another', self.car.base, install=self.garage)
        self.assertEqual(conflict.read_bytes(), b'existing')

    def test_different_pack_filename_can_still_conflict(self):
        self.garage.mkdir()
        other = self.garage / 'custom.car'
        other.write_bytes(f'\ufeff id = {self.car.id} \r\n'.encode('utf-8'))
        with self.assertRaises(FileExistsError):
            cc.stage(self.car, self.out, self.car.base, install=self.garage)
        self.assertFalse(self.out.exists())

    def test_local_conversion_and_explicit_install(self):
        local = self.out.parent / 'download.glb'
        local.write_bytes(glb())
        with mock.patch.object(cc, 'convert', side_effect=lambda data, path: path.write_bytes(b'mesh')):
            self.assertTrue(cc.stage(self.car, self.out, self.car.base, local, install=self.garage))
        folder = self.out / self.car.id
        record = json.loads((folder / 'provenance.json').read_bytes())
        self.assertEqual(record['license'], 'CC0-1.0')
        self.assertEqual(record['sha256'], hashlib.sha256(glb()).hexdigest())
        self.assertEqual(record['asset_url'], self.car.url)
        self.assertTrue(record['mesh_converted'])
        self.assertEqual({f.name for f in self.garage.iterdir()}, {self.car.id + e for e in ('.car', '.mesh')})
        self.assertEqual((self.garage / (self.car.id + '.mesh')).read_bytes(), b'mesh')

    def test_physics_units_and_power_anchor(self):
        car, data = pin_sheet(self.car, sheet(self.car))
        fields, notes = cc.physics(car, car.base, data)
        self.assertEqual(fields['dryMassKg'], 788)
        self.assertEqual(cc.physics(car, 'porsche_959', data)[0]['dryMassKg'], 772)
        self.assertEqual((fields['frontAxleDistM'], fields['rearAxleDistM']), (1.02, 1.22))
        self.assertEqual((fields['frontTrackM'], fields['rearTrackM']), (1.395, 1.375))
        self.assertEqual((fields['lengthM'], fields['widthM'], fields['heightM']), (3.64, 1.55, 1.36))
        self.assertEqual(fields['cgHeightM'], 0.4)
        self.assertEqual(fields['rearWheelRadiusM'], 0.28)
        self.assertEqual(fields['gears'], '3.58,2.24,1.46,1.03')
        self.assertEqual((fields['finalDrive'], fields['revLimiterRpm']), (4.07, 6000))
        self.assertEqual((fields['drive'], fields['aspiration'], fields['cylinders']), ('FWD', 'NA', 4))
        curve = [tuple(map(float, pair.split(':'))) for pair in fields['torqueNm'].split(',')]
        self.assertTrue(all(a[0] < b[0] for a, b in zip(curve, curve[1:])))
        self.assertEqual(max(nm for _, nm in curve), 98)
        self.assertAlmostEqual(max(rpm * nm * math.pi / 30 for rpm, nm in curve), 45000, delta=1)
        self.assertIn('Estimated torque', cc.setup(car, car.base, fields, notes))

    def test_sparse_rally_sheet_labels_estimates_and_inheritance(self):
        car = self.cars['rally_sedan_relampago']
        doc = sheet(car)
        del doc['cilindros'], doc['torque'], doc['fisica']['marchas']
        doc['fisica'].update(tracaoDianteira=.45, potencia=140000, rpmCorte=7200)
        car, data = pin_sheet(car, doc)
        fields, notes = cc.physics(car, car.base, data)
        self.assertEqual(fields['awdFrontTorqueSplit'], .45)
        self.assertEqual(fields['aspiration'], 'TURBO')
        self.assertNotIn('gears', fields)
        self.assertNotIn('cylinders', fields)
        self.assertIn('estimated from power', ' '.join(notes))

    def test_default_fetch_uses_only_selected_spec_and_glb(self):
        car, data = pin_sheet(self.car, sheet(self.car))
        with mock.patch.object(cc, 'download', side_effect=[data, glb()]) as fetch, \
                mock.patch.object(cc, 'convert', side_effect=lambda data, path: path.write_bytes(b'mesh')):
            self.assertTrue(cc.stage(car, self.out, car.base))
        self.assertEqual(fetch.call_args_list, [mock.call(car, spec=True), mock.call(car)])
        folder = self.out / car.id
        self.assertEqual((folder / (car.id + '.json')).read_bytes(), data)
        record = json.loads((folder / 'provenance.json').read_bytes())
        self.assertEqual(record['spec']['sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(record['spec']['url'], car.spec_url)
        self.assertFalse(self.garage.exists())

    def test_local_physics_sheet_never_downloads(self):
        car, data = pin_sheet(self.car, sheet(self.car))
        spec = self.out.parent / 'source.json'
        spec.write_bytes(data)
        with mock.patch.object(cc, 'catalog', return_value={car.id: car}):
            self.assertEqual(cc.main(['fetch', car.id, '--out', str(self.out), '--setup-only',
                                      '--spec-file', str(spec)]), 0)
        tune = self.out / car.id / (car.id + '.car')
        self.assertIn('dryMassKg=788', tune.read_text(encoding='utf-8'))
        self.assertFalse(tune.with_suffix('.glb').exists())

    def test_bad_specs_stop_before_glb(self):
        for change in ({'potencia': 45}, {'massa': False}, {'marchas': [2, 3]},
                       {'bitolaDianteira': 1.9}, {'eixoDianteiro': 0}, {'raioRoda': float('nan')}):
            doc = sheet(self.car)
            doc['fisica'].update(change)
            car, data = pin_sheet(self.car, doc)
            with self.subTest(change=change), self.assertRaises(ValueError):
                cc.physics(car, car.base, data)
        for doc in ({'fisica': {}}, {'id': 'other'}):
            car, data = pin_sheet(self.car, {**sheet(self.car), **doc})
            with mock.patch.object(cc, 'download', return_value=data) as fetch, \
                    self.assertRaisesRegex(ValueError, '--no-spec'):
                cc.stage(car, self.out, car.base, install=self.garage)
            fetch.assert_called_once_with(car, spec=True)
        with self.assertRaisesRegex(ValueError, 'Git blob'):
            cc.physics(car, car.base, data[:-1] + b' ')
        self.assertFalse(self.out.exists())
        self.assertFalse(self.garage.exists())

    def test_unsupported_model_retained_only_for_manual_use(self):
        def unsupported(data, path):
            path.write_bytes(b'partial')
            raise ValueError('unsupported mesh')

        with mock.patch.object(cc, 'download', return_value=glb()) as fetch, \
                mock.patch.object(cc, 'convert', side_effect=unsupported), contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(cc.stage(self.car, self.out, self.car.base, install=self.garage, no_spec=True))
        fetch.assert_called_once_with(self.car)
        folder = self.out / self.car.id
        self.assertTrue((folder / (self.car.id + '.glb')).is_file())
        self.assertFalse((folder / (self.car.id + '.mesh')).exists())
        self.assertFalse(self.garage.exists())


if __name__ == '__main__':
    unittest.main()
