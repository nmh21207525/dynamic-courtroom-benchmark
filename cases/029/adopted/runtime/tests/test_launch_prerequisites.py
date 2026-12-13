from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import launch_gate
from engine import run
from engine.case065.trial import WatchTrial


class LaunchPrerequisitesTests(unittest.TestCase):
    def test_missing_or_incomplete_history_cannot_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(launch_gate, 'ROOT', root), patch.object(launch_gate, 'assert_runtime_allowed'), \
                    patch.object(launch_gate, 'load_formal_credentials') as credentials:
                with self.assertRaises(launch_gate.LaunchBlocked):
                    launch_gate.require_case_ready('031', 'test-version')
                target = root / 'runtime_state/history_clearance.json'
                target.parent.mkdir()
                target.write_text(json.dumps({'freeze_version': 'test-version', 'cases': {'031': {
                    'old_run_stopped': True, 'current_ownership_verified': True}}}))
                target.chmod(0o600)
                with self.assertRaises(launch_gate.LaunchBlocked):
                    launch_gate.require_case_ready('031', 'test-version')
                credentials.assert_not_called()

    def test_protected_credentials_load_without_api_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            root.chmod(0o700)
            target = root / 'formal.json'
            target.write_text(json.dumps({'PACKY_API_KEY': 'synthetic-packy', 'ARK_API_KEY': 'synthetic-ark'}))
            target.chmod(0o600)
            with patch.dict(os.environ, {'COURT_CREDENTIAL_FILE': str(target)}, clear=True):
                launch_gate.load_formal_credentials()
                self.assertEqual(os.environ['PACKY_API_KEY'], 'synthetic-packy')
                self.assertEqual(os.environ['ARK_API_KEY'], 'synthetic-ark')
                target.chmod(0o644)
                with self.assertRaises(launch_gate.LaunchBlocked):
                    launch_gate.load_formal_credentials()

    def test_unknown_dispatch_survives_repeated_settlement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'unknown_dispatch.json').write_text('{}')
            ledger = Mock()
            for attempt in range(3):
                with self.assertRaisesRegex(RuntimeError, 'unknown_dispatch'):
                    run.settle_inflight(root, ledger)
            ledger.add.assert_not_called()

    def test_run_one_uses_independent_unlimited_ledger(self):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / 'synthetic-case'
            output = case / 'runs' / 'gpt_r1'
            world = Mock(execution_protocol='synthetic', manifest={'case_id': 'synthetic-case'})
            world.execution_completion.return_value = {'complete': True}
            state = Mock(d={'stage': 'done', 'flags': {}})
            journal = Mock(entries=[])
            journal.verify.return_value = True
            engine = Mock()
            engine.assert_complete = Mock()
            original_ledger = run.Ledger
            observed = []
            def unlimited_ledger(path, cap_tokens, **kwargs):
                ledger = original_ledger(path, cap_tokens, **kwargs)
                ledger.add(request_hash='synthetic-usage', attempt=1, total_tokens=900_000_000)
                observed.append(ledger)
                return ledger
            with patch.object(run, 'World', return_value=world), patch.object(run, 'RunState', return_value=state), \
                    patch.object(run, 'Journal', return_value=journal), patch.object(run, 'Engine', return_value=engine), \
                    patch.object(run, 'Ledger', side_effect=unlimited_ledger), \
                    patch.object(run.llm, 'candidate'), patch.object(run.llm, 'environment'), \
                    patch('engine.output_exports.finalize_jury_record'), \
                    patch('engine.output_exports.configured_jurors'), patch('reporting.render_run'), \
                    patch('reporting.render_case'), patch.dict(os.environ):
                result = run.run_one(case, output, candidate='packy', mock=False, seed=8,
                                     effort='high', fingerprint='synthetic-version')
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(observed[0].path, (output / 'usage_ledger.jsonl').resolve())
            self.assertIsNone(observed[0].cap)
            self.assertIsNone(observed[0].case_cap)
            self.assertFalse(observed[0].exhausted())
            self.assertEqual(json.loads((output / 'run_config.json').read_text())['effort'], 'high')

    def test_rejected_case065_actions_reach_failure_guard(self):
        trial = WatchTrial.__new__(WatchTrial)
        trial.c = Mock(s={}, stage={'stage_id': 'synthetic-opportunity'})
        trial.history = []
        trial.rejections = []
        trial.sources = Mock(return_value=[])
        trial.receive = Mock(return_value={'action': 'unknown_action', 'parameters_json': 'invalid-json'})
        trial.candidate_turn()
        self.assertEqual(trial.receive.call_count, 3)
        self.assertEqual(trial.c.s['agent_failure']['status'], 'agent_failure')
        self.assertEqual(len(trial.rejections), 3)


if __name__ == '__main__':
    unittest.main()
