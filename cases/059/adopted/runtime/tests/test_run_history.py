import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import launch_gate


class RunHistoryTests(unittest.TestCase):
    def test_independent_gpt_can_launch_while_seed_remains_uncleared(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            evidence = root / 'ownership.json'
            evidence.write_text('{"independent":true}')
            evidence.chmod(0o600)
            row = {'old_run_stopped': True, 'old_restart_disabled': True, 'active_processes': False,
                   'valid_lock': False, 'inflight_request': False, 'completed': False,
                   'risk_or_provider_hold': False, 'current_ownership_verified': True,
                   'state_isolated': True, 'cache_isolated': True, 'evidence_path': str(evidence),
                   'evidence_sha256': hashlib.sha256(evidence.read_bytes()).hexdigest()}
            target = root / 'runtime_state/history_clearance.json'
            target.parent.mkdir()
            record = {'freeze_version': 'synthetic-freeze', 'evidence_sha256': row['evidence_sha256'],
                      'cases': {'029': {'runs': {'gpt_r1': row}}}}
            target.write_text(json.dumps(record))
            target.chmod(0o600)
            with patch.object(launch_gate, 'ROOT', root), patch.object(launch_gate, 'assert_runtime_allowed'), \
                    patch.object(launch_gate, 'load_formal_credentials') as credentials:
                launch_gate.require_case_ready('029', 'synthetic-freeze', 'gpt_r1')
                credentials.assert_called_once()
                for name in ('seed_r1', None):
                    with self.assertRaises(launch_gate.LaunchBlocked):
                        launch_gate.require_case_ready('029', 'synthetic-freeze', name)
                evidence.write_text('{"independent":false}')
                with self.assertRaises(launch_gate.LaunchBlocked):
                    launch_gate.require_case_ready('029', 'synthetic-freeze', 'gpt_r1')


if __name__ == '__main__':
    unittest.main()
