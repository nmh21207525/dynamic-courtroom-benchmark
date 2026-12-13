"""Offline checks for relocated launchers and the enum-limit correction."""
import os
import contextlib
import io
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from run_case import select_transport, preflight
from tools.repair_006_quality import repair_schema


class PortabilityTests(unittest.TestCase):
    def test_explicit_cli_is_preserved(self):
        with patch.dict(os.environ, {'CODEX_EXECUTABLE': '/custom/codex'}):
            select_transport('codex_cli')
            self.assertEqual(os.environ['CODEX_EXECUTABLE'], '/custom/codex')

    def test_path_cli_is_discovered_without_original_server_path(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch('run_case.shutil.which', return_value='/portable/bin/codex'), \
                patch.object(Path, 'is_file', return_value=False):
            select_transport('codex_cli')
            self.assertEqual(os.environ['CODEX_EXECUTABLE'], '/portable/bin/codex')

    def test_large_reference_set_does_not_expand_schema_enum(self):
        schema = repair_schema(['Q%02d' % n for n in range(1, 18)],
                               ['E%05d' % n for n in range(6000)])
        def enum_count(node):
            if isinstance(node, dict):
                return len(node.get('enum', [])) + sum(enum_count(v) for k, v in node.items() if k != 'enum')
            if isinstance(node, list):
                return sum(enum_count(v) for v in node)
            return 0
        self.assertEqual(enum_count(schema), 17 * 3)

    def test_repeated_preflight_requests_are_fresh_and_old_cache_is_preserved(self):
        from engine.llm import ResponsesBackend
        def reply(client, body):
            return {'model': client.model, 'status': 'completed', 'output_text': '{"text":"ok"}',
                    'usage': {'input_tokens': 1, 'output_tokens': 1, 'total_tokens': 2}}
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(os.environ, {'PACKY_API_KEY': 'offline-test-key', 'ARK_API_KEY': 'offline-test-key',
                                        'LEGAL_PACKY_TRANSPORT': 'http'}), \
                patch.object(ResponsesBackend, '_request', autospec=True, side_effect=reply) as request, \
                contextlib.redirect_stdout(io.StringIO()):
            case = Path(directory) / '006_Wilson'
            case.mkdir()
            preflight(case, 'http', False, 'same-frozen-fingerprint')
            run = case / 'runs/api_preflight'
            first = json.loads((run / 'summary.json').read_text())
            first_cache = {p.name: p.read_bytes() for p in (run / 'call_cache').glob('*.json')}
            preflight(case, 'http', False, 'same-frozen-fingerprint')
            second = json.loads((run / 'summary.json').read_text())
            self.assertEqual(request.call_count, 10)
            self.assertNotEqual(first['check_id'], second['check_id'])
            self.assertEqual(len(list((run / 'check_history').glob('*.json'))), 2)
            self.assertEqual(len(list((run / 'call_cache').glob('*.json'))), 10)
            for name, content in first_cache.items():
                self.assertEqual((run / 'call_cache' / name).read_bytes(), content)


if __name__ == '__main__':
    unittest.main()
