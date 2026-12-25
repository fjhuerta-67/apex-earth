"""Test the Windows garage prompt offline, without modifying any real garage."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import garage


class GaragePromptTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / 'Test project'
        self.folder = self.root / 'Saved' / 'CarPacks'
        self.folder.mkdir(parents=True)
        self.enterContext(patch.object(garage, '__file__', str(self.root / 'scripts' / 'garage.py')))
        self.enterContext(patch.dict(garage.os.environ, {'LOCALAPPDATA': str(self.root / 'Local')}))
        self.fetch = self.enterContext(patch.object(garage.car_catalog, 'main', return_value=0))
        self.output = self.enterContext(redirect_stdout(StringIO()))

    def choose(self, *responses):
        with patch('builtins.input', side_effect=responses):
            return garage.main()

    def test_browse_and_cancel_do_not_download(self):
        self.choose('no such entry', 'awd', '', 'q')
        self.choose('bombom', '1', '1', '')
        self.fetch.assert_not_called()

    def test_reject_unrelated_directory_before_download(self):
        with self.assertRaisesRegex(SystemExit, 'Nothing downloaded'):
            self.choose('bombom', '1', str(self.root))
        self.fetch.assert_not_called()

    def test_localappdata_and_full_path(self):
        local = self.root / 'Local' / 'ApexEarth' / 'Saved' / 'CarPacks'
        local.mkdir(parents=True)
        self.assertEqual(garage.locations(self.root), [local, self.folder])
        for selection in ('1', f'"{local}"'):
            self.assertEqual(self.choose('FWD bombom', '1', selection, 'Y'), 0)
            self.fetch.assert_called_once_with(['fetch', 'street_hatchback_bombom', '--out',
                                               str(self.root / 'Saved' / 'CarSources'), '--install', str(local)])
            self.fetch.reset_mock()

    def test_missing_physics_and_failed_import(self):
        self.choose('turquesa', '1', '1', 'n')
        self.fetch.assert_not_called()
        self.assertIn('no usable physics sheet', self.output.getvalue())
        self.fetch.return_value = 1
        self.assertEqual(self.choose('turquesa', '1', '1', 'y'), 1)
        self.assertIn('--no-spec', self.fetch.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
