import json
from pathlib import Path
import subprocess
import sys
import unittest


class OfflineInspectTest(unittest.TestCase):
    def test_original_manager_offline_prepare(self):
        root = Path(__file__).resolve().parent
        result = subprocess.run([sys.executable, '-IBu', str(root / 'launcher.zip'), '_inspect', '--home', r'/srv/example-user', '--case', '025'],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout)
        self.assertTrue(value['eligible'])
        self.assertEqual(value['court']['stage'], 'r4_verdict')
        self.assertEqual(value['court']['completed_steps'], 15)


if __name__ == '__main__':
    unittest.main()
