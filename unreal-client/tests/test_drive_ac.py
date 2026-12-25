"""Offline tests for the Drive in Assetto Corsa companion CLI."""
from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import drive_ac


def _fake_zip(track_id: str, extra: dict[str, bytes] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr(f'content/tracks/{track_id}/{track_id}.kn5', b'sc6969dummy')
        zf.writestr(f'content/tracks/{track_id}/ui/ui_track.json', json.dumps({'name': 'Test Road'}).encode())
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


class DriveAcTest(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.tmp = Path(td.name)
        self.base = self.tmp / 'tc'
        self.slug = 'demo-road-1234abcd'
        self.tid = 'apex_demo_road_1234abcd'
        stage = self.base / 'compiled' / self.slug
        stage.mkdir(parents=True)
        (stage / 'meta.json').write_text(json.dumps({'id': self.slug, 'name': 'Demo Road', 'lengthM': 5000}))
        self.exports = self.tmp / 'exports'
        self.enterContext(patch.dict(drive_ac.os.environ, {'TRACK_COMPILER_DIR': str(self.base)}))
        self.enterContext(patch.object(drive_ac, 'EXPORTS', self.exports))
        self.out = self.enterContext(redirect_stdout(io.StringIO()))
        self.calls: list[tuple[bool, Path | None]] = []
        self.fake_pkg = types.ModuleType('track_compiler.ac_export')
        self.fake_pkg.ac_id = lambda s: 'apex_' + s.replace('-', '_')

        def _build(_folder, *, aerial=False, cache_dir=None):
            self.calls.append((aerial, cache_dir))
            return _fake_zip(self.tid, {f'content/tracks/{self.tid}/extension/ext_config.ini': b'[ABOUT]\n'})

        self.fake_pkg.build_package = _build
        self.fake_pipe = types.ModuleType('track_compiler.pipeline')
        self.fake_pipe.list_compiled_tracks = lambda b: [{'id': self.slug, 'name': 'Demo Road', 'lengthM': 5000}]
        self.fake_pipe.compile_route = unittest.mock.MagicMock(return_value={'id': self.slug, 'name': 'Demo Road', 'lengthM': 5000})
        self.fake_root = types.ModuleType('track_compiler')
        self.enterContext(patch.dict(sys.modules, {
            'track_compiler': self.fake_root,
            'track_compiler.ac_export': self.fake_pkg,
            'track_compiler.pipeline': self.fake_pipe,
        }))

    def test_list_and_noninteractive_export(self):
        self.assertEqual(drive_ac.main(['--list']), 0)
        self.assertIn(self.slug, self.out.getvalue())
        out_zip = self.tmp / 'out.zip'
        self.assertEqual(drive_ac.main(['--track', self.slug, '--out', str(out_zip)]), 0)
        self.assertTrue(out_zip.is_file())
        self.assertEqual(self.calls[-1][0], False)
        # --aerial forwards cleanly without prompting.
        aerial_zip = self.tmp / 'aerial.zip'
        self.assertEqual(drive_ac.main(['--track', self.slug, '--aerial', '--out', str(aerial_zip)]), 0)
        self.assertEqual(self.calls[-1][0], True)
        # Refuses overwrite of explicit --out.
        self.assertEqual(drive_ac.main(['--track', self.slug, '--out', str(out_zip)]), 1)

    def test_default_export_suffixes_without_overwrite(self):
        self.assertEqual(drive_ac.main(['--track', self.slug]), 0)
        self.assertEqual(drive_ac.main(['--track', self.slug]), 0)
        self.assertTrue((self.exports / f'{self.tid}.zip').is_file())
        self.assertTrue((self.exports / f'{self.tid}-2.zip').is_file())

    def test_rejects_traversal_and_unsafe_extension(self):
        for bad in (
            {'content/tracks/other/x.txt': b'no'},
            {f'content/tracks/{self.tid}/bad.exe': b'no'},
            {f'content/tracks/{self.tid}/../escape.txt': b'no'},
            {f'content/tracks/{self.tid}/con.txt': b'no'},
        ):
            self.fake_pkg.build_package = lambda _f, b=bad, **_kw: _fake_zip(self.tid, b)
            self.assertEqual(drive_ac.main(['--track', self.slug]), 1)

    def test_windows_install_requires_acs_and_confirm(self):
        ac_root = self.tmp / 'assettocorsa'
        (ac_root / 'content' / 'tracks').mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, 'acs.exe'):
            drive_ac.install_target(ac_root, self.tid)
        (ac_root / 'acs.exe').write_bytes(b'MZ')
        with patch.object(drive_ac, 'WINDOWS', True), \
             patch('builtins.input', side_effect=['1', 'n', str(ac_root), 'INSTALL', 'n']):
            self.assertEqual(drive_ac.main([]), 0)
        self.assertTrue((ac_root / 'content' / 'tracks' / self.tid / 'extension' / 'ext_config.ini').is_file())
        installed = ac_root / 'content' / 'tracks' / self.tid
        self.assertTrue((installed / f'{self.tid}.kn5').is_file())
        # Refuses replacing an already installed track.
        with self.assertRaises(FileExistsError):
            drive_ac.install_target(ac_root, self.tid)


if __name__ == '__main__':
    unittest.main()
