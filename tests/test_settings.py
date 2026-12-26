import pickle
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from visa_mapping import settings


class SettingsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'sub' / 'settings.json'
        patcher = mock.patch.object(settings, 'settings_path', return_value=self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_round_trip(self):
        data = {'config': {'target_host': '192.168.1.10'}, 'log_level': 'WARN'}
        settings.save(data)
        self.assertEqual(settings.load(), data)

    def test_missing_or_broken_file_gives_empty_dict(self):
        self.assertEqual(settings.load(), {})
        self.path.parent.mkdir(parents=True)
        for content in (b'{not json', b'[1, 2]', pickle.dumps({'a': 1})):
            self.path.write_bytes(content)
            self.assertEqual(settings.load(), {}, content)


class SettingsPathTest(unittest.TestCase):
    def test_lives_in_user_config_dir(self):
        with mock.patch.object(settings.sys, 'platform', 'linux'), \
                mock.patch.dict(settings.os.environ, {'XDG_CONFIG_HOME': '/home/u/.cfg'}):
            self.assertEqual(settings.settings_path(),
                             Path('/home/u/.cfg/visa-mapping-tool/settings.json'))


if __name__ == '__main__':
    unittest.main()
