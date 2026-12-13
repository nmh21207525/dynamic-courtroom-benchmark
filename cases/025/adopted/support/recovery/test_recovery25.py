import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery
import stream25


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=ROOT)
        self.root = Path(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def fixture(self):
        return {'stage': 'r4_verdict', 'execution_protocol': 'fixed-four-round-v1',
                'case_extension': {'case_id': 'CA-PILOT-025', 'court_state': {},
                                   'model_requests': [{'role': 'R_JUROR_01', 'context': {'literal': '\\n\n{} é'}, 'accepted_response': {'vote': 0}},
                                                      {'role': 'R_JUROR_02', 'context': {}, 'accepted_response': {'vote': 1}}]}}

    def test_streaming_roundtrip_preserves_every_byte_and_history(self):
        path = self.root / 'state.json'
        original = json.dumps(self.fixture(), ensure_ascii=False, indent=1).encode()
        path.write_bytes(original)
        value = stream25.load(path, threshold=0, block=257)
        self.assertTrue(all(isinstance(row, stream25.Row) for row in value['case_extension']['model_requests']))
        self.assertEqual(value, self.fixture())
        stream25.save(path, value)
        self.assertEqual(path.read_bytes(), original)
        rows = value['case_extension']['model_requests']
        rows.append({'role': 'R_JUROR_03', 'accepted_response': {'vote': 2}})
        stream25.save(path, value)
        decoded = json.loads(path.read_bytes())
        self.assertEqual(decoded['case_extension']['model_requests'][:2], self.fixture()['case_extension']['model_requests'])
        self.assertEqual(len(decoded['case_extension']['model_requests']), 3)

    def test_offline_native_partial_write_reproduction_and_repaired_rollback(self):
        sys.path.insert(0, str(recovery.CASE.parent))
        from engine.engine import RunState
        path = self.root / 'state.json'
        value = self.fixture()
        path.write_text(json.dumps(value, ensure_ascii=False, indent=1))
        original = path.read_bytes()
        state = RunState(path)
        original_write = Path.write_text

        def disk_failure(target, text, *args, **kwargs):
            if target.suffix == '.tmp':
                target.write_bytes(text.encode()[:128])
                raise OSError(errno.ENOSPC, 'offline injected partial native write')
            return original_write(target, text, *args, **kwargs)

        with patch.object(Path, 'write_text', disk_failure):
            with self.assertRaises(OSError):
                state.save()
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(path.with_suffix('.tmp').stat().st_size, 128)
        path.with_suffix('.tmp').rename(self.root / 'original-partial-write.evidence')

        def fail_after_prefix(output, chunk):
            output.write(chunk[:1])
            raise OSError(errno.ENOSPC, 'offline injected streaming write failure')

        with self.assertRaises(OSError):
            stream25.save(path, value, writer=fail_after_prefix)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(list(self.root.glob('.state.json.stream-*')), [])
        stream25.save(path, value)
        self.assertEqual(path.read_bytes(), original)

    def test_native_lock_conflict(self):
        path = self.root / 'case.lock'
        path.touch()
        with path.open('rb') as first, path.open('rb') as second:
            fcntl.flock(first, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_native_success_cache_reuse_does_not_dispatch_or_duplicate_usage(self):
        sys.path.insert(0, str(recovery.CASE.parent))
        from engine import llm
        from engine.ledger import Ledger
        recovery.attach_cache()
        run = self.root / 'runs/gpt_r1'
        run.mkdir(parents=True)
        ledger = Ledger(self.root / 'usage_ledger.jsonl', 1, run_dir=run)
        ledger.set_context('step-15')
        with patch.dict(os.environ, {'PACKY_API_KEY': 'offline-private-placeholder-credential', 'LEGAL_PACKY_TRANSPORT': 'codex_cli'}):
            backend = llm.ResponsesBackend('packy', 'gpt-6.1-sol', 'high', ledger)
        body = {'model': backend.model, 'instructions': 'offline test', 'input': 'packet',
                'reasoning': {'effort': 'high'}, 'max_output_tokens': 8192, 'store': False}
        key = hashlib.sha256(llm.canonical({'transport': backend.transport, 'endpoint': backend.base, 'slot': 'step-15/1', 'body': body}).encode()).hexdigest()
        response = {'text': '{"value":1}', 'usage': {'input_tokens': 1, 'output_tokens': 1, 'total_tokens': 2}}
        record = {'request_hash': key, 'slot': 'step-15/1', 'attempt': 1, 'ok': True, 'total_tokens': 2}
        cache = run / 'call_cache' / (key + '.json')
        cache.parent.mkdir()
        cache.write_text(json.dumps({'request_hash': key, 'response': response, 'record': record}))
        with patch.object(llm.ResponsesBackend, '_request', side_effect=AssertionError('duplicate network request')) as request:
            for repeat in range(2):
                ledger.set_context('step-15')
                self.assertEqual(backend.call('offline test', 'packet'), response)
            request.assert_not_called()
        self.assertEqual(len(ledger.path.read_text().splitlines()), 1)
        self.assertEqual(len((run / 'model_io.jsonl').read_text().splitlines()), 1)
        self.assertFalse((run / 'inflight_request.json').exists())

    def test_streamed_jury_and_replay_keep_original_content(self):
        value = self.fixture()
        jury = {'protocol': 'jury-record-1.0', 'juror_inputs': value['case_extension']['model_requests']}
        self.assertEqual(b''.join(stream25.parts(jury, indent=2)), json.dumps(jury, ensure_ascii=False, indent=2).encode())
        state = self.root / 'state.json'
        state.write_text(json.dumps(value, ensure_ascii=False, indent=1))
        loaded = stream25.load(state, threshold=0)
        self.assertEqual(b''.join(stream25.parts(loaded, indent=2)), json.dumps(value, ensure_ascii=False, indent=2).encode())
        expected = hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        self.assertEqual(stream25.digest(loaded), expected)


if __name__ == '__main__':
    unittest.main()
