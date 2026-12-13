"""Production HTTP request serialization and scoring proof checks without network."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import risk_gate
from engine import llm
from engine.ledger import Ledger
from scoring import formal
import test_formal_launch


class WireInputTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix='court-wire-input-'))).resolve()
        self.stack.enter_context(mock.patch.object(risk_gate, 'STATE', self.root / 'runtime_state'))
        self.stack.enter_context(mock.patch.object(llm, 'assert_dispatch_allowed', return_value=None))
        self.stack.enter_context(mock.patch.object(llm, 'assert_runtime_allowed', return_value=None))
        self.stack.enter_context(mock.patch.dict(llm.os.environ, {
            'PACKY_API_KEY': 'synthetic-wire-packy', 'ARK_API_KEY': 'synthetic-wire-ark',
            'LEGAL_PACKY_TRANSPORT': 'http'}, clear=True))
        for target in ('socket.socket.connect', 'socket.socket.connect_ex', 'socket.create_connection'):
            self.stack.enter_context(mock.patch(target, side_effect=AssertionError('external_network_forbidden')))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))

    def response(self, model, output):
        return io.BytesIO(json.dumps({'id': 'synthetic-wire-receipt', 'model': model, 'status': 'completed',
            'output_text': output, 'usage': {'input_tokens': 5, 'output_tokens': 1, 'total_tokens': 6}}).encode())

    def test_actual_packy_http_bytes_match_cache_journal_and_scoring_proof(self):
        run = self.root / 'runs/gpt_r1'
        ledger = Ledger(run / 'quality_usage_ledger.jsonl', None, run_dir=run)
        ledger.set_context('formal-score-gpt-initial')
        backend = llm.scorer('packy', ledger)
        instructions = 'Synthetic instructions unchanged.'
        original = '  Synthetic Unicode 测试\n\nExact whitespace.\n'
        schema = {'type': 'object', 'properties': {'answer': {'type': 'string'}},
                  'required': ['answer'], 'additionalProperties': False}
        request_bytes = []

        def urlopen(request, timeout):
            self.assertEqual(request.full_url, backend.base + '/responses')
            self.assertEqual(request.get_method(), 'POST')
            request_bytes.append(request.data)
            body = json.loads(request.data)
            self.assertEqual(body['input'], [{'role': 'user', 'content': [{'type': 'input_text', 'text': original}]}])
            self.assertEqual(body['instructions'], instructions)
            self.assertEqual(body['reasoning'], {'effort': 'high'})
            self.assertEqual(body['text']['format']['schema'], schema)
            return self.response(backend.model, '{"answer":"accepted"}')

        with mock.patch.object(llm.urllib.request, 'urlopen', side_effect=urlopen) as transport:
            reply = backend.json_call(instructions, original, schema, 'synthetic_score', role='SCORER')
            proof = formal._proof(run, backend, reply, instructions, original, schema, 'synthetic_score')
            physical = {'transport': backend.transport, 'endpoint': backend.base,
                        'slot': 'formal-score-gpt-initial/1', 'body': json.loads(request_bytes[0])}
            expected_hash = hashlib.sha256(llm.canonical(physical).encode()).hexdigest()
            self.assertEqual(proof['request_hash'], expected_hash)
            self.assertEqual(proof['request_sha256'], expected_hash)
            cache = json.loads((run / 'call_cache' / (expected_hash + '.json')).read_text())
            self.assertEqual(cache['record']['request_hash'], expected_hash)
            model_io = list(formal.rows(run / 'model_io.jsonl'))
            self.assertEqual(llm.canonical(model_io[0]['request']).encode(), request_bytes[0])
            self.assertEqual(formal._verify_proof(run, proof), reply)
            ledger.set_context('formal-score-gpt-initial')
            self.assertEqual(backend.json_call(instructions, original, schema, 'synthetic_score', role='SCORER'), reply)
            self.assertEqual(transport.call_count, 1)

    def test_ark_and_legacy_cli_input_representation_unchanged(self):
        original = 'Synthetic exact text\n'
        ledger = Ledger(self.root / 'usage.jsonl', None, run_dir=self.root / 'run')
        ark = llm.candidate('ark', ledger)
        self.assertEqual(ark.request_body('instructions', original)['input'], original)
        self.assertIs(ark.request_body('instructions', original)['store'], False)
        packy = llm.candidate('packy', ledger)
        packy.transport = 'codex_cli'
        self.assertEqual(packy.request_body('instructions', original)['input'], original)
        self.assertIs(packy.request_body('instructions', original)['store'], False)

    def test_nonmock_formal_dual_scoring_uses_real_http_adapter_and_four_proofs(self):
        fixture = test_formal_launch.FormalLaunchTests()
        fixture.root = self.root
        case = self.root / 'cases/029'
        observed = []

        def urlopen(request, timeout):
            body = json.loads(request.data)
            model = body['model']
            if model == 'gpt-6-sol':
                self.assertIsInstance(body['input'], list)
                text = body['input'][0]['content'][0]['text']
            else:
                self.assertEqual(model, 'doubao-seed-evolving')
                self.assertIsInstance(body['input'], str)
                text = body['input']
            json.loads(text)
            observed.append((model, request.data))
            reply = {'items': [{'id': 'Q01', 'score': 1, 'evidence': ['synthetic_event'],
                               'reason': 'Synthetic valid score.'}], 'severe_errors': []}
            return self.response(model, json.dumps(reply))

        with mock.patch.object(formal, '_snapshot', fixture.fixture_snapshot), \
                mock.patch.object(llm.urllib.request, 'urlopen', side_effect=urlopen):
            for run_name in formal.RUNS:
                run = case / 'runs' / run_name
                summary = formal.grade_formal(case, run, mock=False)
                self.assertEqual(summary['status'], 'completed')
                for name in formal.GRADERS:
                    record = formal.load(run / 'formal_scores' / ('grader_' + name + '.json'))
                    proof = record['receipts'][0]
                    io_records = list(formal.rows(run / 'model_io.jsonl'))
                    io_record = next(row for row in io_records if row['request_hash'] == proof['request_hash'])
                    expected = {'transport': 'http', 'endpoint': 'https://cf.api.fan/v1' if name == 'gpt' else 'https://ark.cn-beijing.volces.com/api/v3',
                                'slot': proof['slot'], 'body': io_record['request']}
                    self.assertEqual(formal.digest(expected), proof['request_hash'])
                    self.assertEqual(formal._verify_proof(run, proof)['items'][0]['id'], 'Q01')
            matrix = formal.build_four_scores(case)
        self.assertEqual(len(observed), 4)
        self.assertEqual(len(matrix['scores']), 4)


if __name__ == '__main__':
    unittest.main()
