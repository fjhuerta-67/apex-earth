"""Offline tests for the local licensed car importer CLI and wizard."""
from __future__ import annotations

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import import_car


def _minimal_glb() -> bytes:
    head = b'{"asset":{"version":"2.0"}} '
    return struct.pack('<4sIII4s', b'glTF', 2, 12 + 8 + len(head), len(head), b'JSON') + head


def _fake_convert(data, path, options):
    Path(path).write_bytes(b'APXCAR02_STUB')
    return {'vertices': 8, 'triangles': 12, 'atlas': options['atlas'], 'wheelbase': 2.27, 'warnings': []}


class ImportCarTest(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.garage = self.tmp / 'Saved' / 'CarPacks'
        self.garage.mkdir(parents=True)
        self.glb = self.tmp / 'coupe.glb'
        self.glb.write_bytes(_minimal_glb())
        self.tune = self.tmp / 'custom.car'
        self.tune.write_text('version=1\nid=donor\nname=Donor\nbase=porsche_959\ndryMassKg=1350\n', encoding='utf-8')
        self.out = self.enterContext(redirect_stdout(StringIO()))

    def _base_args(self):
        return [
            str(self.glb), '--base', 'porsche_959', '--id', 'my_coupe', '--name', 'My Coupe',
            '--garage', str(self.garage), '--credit', 'Test Artist',
            '--license', 'CC BY-SA 4.0', '--source', 'https://example.org/model', '--authorized',
        ]

    def test_sources_prints_offline_leads(self):
        self.assertEqual(import_car.main(['--sources']), 0)
        text = self.out.getvalue()
        self.assertIn('0530aa8fa4b74427a71c961a5bdd7087', text)
        self.assertIn('dcc9c509847949fd809ec8f9f6c54557', text)

    def test_cli_install_and_no_overwrite(self):
        with patch.object(import_car, 'convert', side_effect=_fake_convert) as conv:
            rc = import_car.main(self._base_args() + ['--tune', str(self.tune), '--forward=-Z', '--atlas', '512'])
        self.assertEqual(rc, 0)
        conv.assert_called_once()
        self.assertEqual(conv.call_args.args[2]['forward'], '-Z')
        car_text = (self.garage / 'my_coupe.car').read_text(encoding='utf-8')
        self.assertIn('id=my_coupe', car_text)
        self.assertIn('dryMassKg=1350', car_text)
        prov = json.loads((self.garage / 'my_coupe.provenance.json').read_text(encoding='utf-8'))
        self.assertEqual(prov['credit'], 'Test Artist')
        self.assertTrue(prov['authorized_by_importer'])
        self.assertEqual((self.garage / 'my_coupe.mesh').read_bytes(), b'APXCAR02_STUB')
        # Second install must fail without overwriting.
        with self.assertRaises(FileExistsError):
            import_car.main(self._base_args())

    def test_rejects_mismatched_base_and_missing_auth_and_bad_urls(self):
        bad_tune = self.tmp / 'wrong.car'
        bad_tune.write_text('version=1\nid=d\nname=D\nbase=bmw_2002_turbo\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'same base'):
            import_car.main(self._base_args() + ['--tune', str(bad_tune)])
        with self.assertRaises(SystemExit):
            import_car.main([a for a in self._base_args() if a != '--authorized'])
        args = self._base_args()
        args[args.index('https://example.org/model')] = 'https://example.org/model?token=secret'
        with self.assertRaisesRegex(ValueError, 'query'):
            import_car.main(args)
        with self.assertRaisesRegex(ValueError, 'network path'):
            import_car.local_path('//server/share/car.glb')

    def test_wizard_cancel_writes_nothing(self):
        responses = [
            's', str(self.glb), 'My Coupe', 'wiz_coupe', '2', '', str(self.garage),
            'n', 'Artist', 'Original', 'Local project', 'no',
        ]
        with patch('builtins.input', side_effect=responses), \
             patch.object(import_car.garage, 'locations', return_value=[self.garage]):
            self.assertEqual(import_car.main([]), 0)
        self.assertEqual(list(self.garage.iterdir()), [])

    def test_wizard_installs_on_import(self):
        responses = [
            str(self.glb), 'My Coupe', 'wiz_coupe', '2', '', '1',
            'n', 'Artist', 'Original', 'Local project', 'IMPORT',
        ]
        with patch('builtins.input', side_effect=responses), \
             patch.object(import_car.garage, 'locations', return_value=[self.garage]), \
             patch.object(import_car, 'convert', side_effect=_fake_convert):
            self.assertEqual(import_car.main([]), 0)
        self.assertTrue((self.garage / 'wiz_coupe.car').is_file())


if __name__ == '__main__':
    unittest.main()
