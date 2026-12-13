"""No-network recovery regressions. All model replies and waits are injected."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import urllib.error
from unittest.mock import patch

from engine.codex_transport import (CODE_MODE_NOTICE, LEGACY_VIEW_IMAGE_NOTICE,
                                   CodexTransport, CodexTransportError)
from engine.failure_policy import permanent_failure
from engine.ledger import Ledger
from engine.llm import (BackendError, ResponsesBackend, StopRequested,
                        _remote_diagnostic, recovery_settings)

SCHEMA = {'type': 'object', 'properties': {'text': {'type': 'string'}},
          'required': ['text'], 'additionalProperties': False}
REPLY = {'model': 'gpt-5.6-sol', 'status': 'completed',
         'output_text': '{"text":"ok"}',
         'usage': {'input_tokens': 10, 'output_tokens': 4, 'total_tokens': 14}}


def state():
    return {'native_events': [], 'diagnostics': [], 'thread_started': False,
            'turns_started': 0, 'completed_turns': 0, 'usage': None,
            'agent_messages': [], 'requested_model': 'gpt-5.6-sol',
            'stderr_bytes': 0}


class TransportRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.run = self.root / 'runs' / 'unit'
        self.config = self.root / 'config.json'
        self.config.write_text(json.dumps({'recovery': {
            'request_timeout_seconds': 600, 'heartbeat_seconds': 30,
            'retry_initial_seconds': 5, 'retry_max_seconds': 180,
            'retry_jitter_seconds': 0}}))
        self.env = patch.dict(os.environ, {'PACKY_API_KEY': 'fixture-credential',
                                          'LEGAL_PACKY_TRANSPORT': 'http'})
        self.env.start()
        self.ledger = Ledger(self.root / 'usage_ledger.jsonl', 100000,
                             run_dir=self.run)
        self.ledger.set_context('step-1')
        self.client = ResponsesBackend('packy', 'gpt-5.6-sol', 'medium',
                                       self.ledger, config_path=self.config)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def call(self):
        return self.client.json_call('Return JSON only', 'fixture', SCHEMA,
                                     role='R_DEFENSE')

    def rows(self):
        return [json.loads(line) for line in
                (self.run / 'call_attempts.jsonl').read_text().splitlines()]

    def test_production_timeout_minimum_and_explicit_test_override(self):
        self.assertEqual(self.client.timeout, 600)
        self.assertEqual(CodexTransport().timeout, 600)
        self.assertEqual(CodexTransport(timeout=1200).timeout, 1200)
        self.config.write_text('{"recovery":{"request_timeout_seconds":179}}')
        with self.assertRaisesRegex(BackendError, 'at least 180'):
            recovery_settings(self.config)
        self.config.write_text('{}')
        client = ResponsesBackend('packy', 'gpt-5.6-sol', 'medium', self.ledger,
                                  config_path=self.config, timeout=0.01)
        self.assertEqual(client.timeout, 0.01)

    def test_same_timeout_passed_to_http_and_codex(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self): return json.dumps(REPLY).encode()
        with patch('urllib.request.urlopen', return_value=Response()) as urlopen:
            self.client._request({})
            self.assertEqual(urlopen.call_args.kwargs['timeout'], 600)
        self.client.transport = 'codex_cli'
        with patch('engine.codex_transport.CodexTransport') as cli:
            cli.return_value.call.return_value = REPLY
            self.client._request({})
            self.assertEqual(cli.call_args.kwargs['timeout'], 600)
        self.assertEqual(CodexTransport(timeout=600)._settings()[
            'model_providers.legal_benchmark_cli.stream_idle_timeout_ms'], 600000)

    def test_actual_cli_transient_codes_continue_beyond_old_two_attempts(self):
        codes = ['codex_incomplete', 'codex_event_stream_incomplete',
                 'codex_process_failed', 'codex_usage_invalid',
                 'codex_event_json_invalid', 'codex_timeout',
                 'codex_output_invalid', 'codex_output_missing',
                 'codex_output_mismatch', 'codex_request_failed']
        failures = [CodexTransportError(code, 'temporary stream failure')
                    for code in codes]
        with patch.object(self.client, '_request', side_effect=failures + [REPLY]) as req, \
                patch.object(self.client, '_wait') as wait:
            self.assertEqual(self.call(), {'text': 'ok'})
            self.assertEqual(req.call_count, len(codes) + 1)
            self.assertEqual(wait.call_count, len(codes))
        rows = self.rows()
        self.assertEqual(len({r['request_hash'] for r in rows}), 1)
        self.assertEqual([r['attempt'] for r in rows], list(range(1, 12)))
        self.assertEqual(self.ledger.unknown_calls, len(codes))
        self.assertTrue(all(r['total_tokens'] is None for r in rows[:-1]))
        self.assertEqual(self.ledger.used, 14)
        self.assertFalse((self.run / 'retry_state.json').exists())

    def test_bad_responses_do_not_enter_cache_and_have_preserved_usage(self):
        missing_usage = {k: v for k, v in REPLY.items() if k != 'usage'}
        replies = [[], {**REPLY, 'output_text': ''},
                   {**REPLY, 'output_text': '{"text":'},
                   {**REPLY, 'output_text': '{"wrong":true}'},
                   {**REPLY, 'status': 'incomplete'}, missing_usage,
                   {'error': {'status': 503, 'message': 'Temporarily overloaded'}},
                   REPLY]
        with patch.object(self.client, '_request', side_effect=replies), \
                patch.object(self.client, '_wait'):
            self.assertEqual(self.call(), {'text': 'ok'})
        rows = self.rows()
        self.assertEqual([r['ok'] for r in rows], [False] * 7 + [True])
        self.assertEqual(len(list((self.run / 'call_cache').glob('*.json'))), 1)
        self.assertEqual(self.ledger.unknown_calls, 3)
        self.assertEqual(self.ledger.used, 14 * 5)

    def test_native_error_not_confused_with_startup_advisory(self):
        error = CodexTransportError('codex_request_failed', 'request failed',
            evidence={'diagnostics': [{'category': 'cli_notice',
                                      'message': 'Check configuration for optional advisory'}],
                      'native_events': [{'type': 'error',
                                         'message': 'HTTP 503 model temporarily not available due to capacity'}]})
        diagnostic = _remote_diagnostic(error)
        self.assertIsNone(permanent_failure(diagnostic))
        self.assertEqual(self.client._retry_kind(error, diagnostic), 'codex_transient')

    def test_retry_after_and_retry_state_recorded(self):
        err = urllib.error.HTTPError('https://fixture.invalid', 429, 'Busy',
                                    {'Retry-After': '240'}, io.BytesIO(b'Try later'))
        snapshots = []
        def inspect_wait(delay):
            snapshots.append((delay, json.loads((self.run / 'retry_state.json').read_text())))
        with patch.object(self.client, '_request', side_effect=[err, REPLY]), \
                patch.object(self.client, '_wait', side_effect=inspect_wait):
            self.call()
        self.assertEqual(snapshots[0][0], 240)
        self.assertFalse(snapshots[0][1]['state_advanced'])
        self.assertEqual(snapshots[0][1]['request_timeout_seconds'], 600)

    def test_permanent_errors_are_not_retried(self):
        errors = [
            urllib.error.HTTPError('https://fixture.invalid', 401, 'Unauthorized', {},
                                   io.BytesIO(b'Token expired')),
            urllib.error.HTTPError('https://fixture.invalid', 403, 'Forbidden', {},
                                   io.BytesIO(b'Use authorized client')),
            urllib.error.HTTPError('https://fixture.invalid', 429, 'Quota', {},
                                   io.BytesIO(b'Insufficient balance')),
            CodexTransportError('codex_tool_use_blocked', 'tool execution'),
            CodexTransportError('codex_notice_requires_review', 'unknown isolation warning'),
            CodexTransportError('codex_config_rejected', 'unsupported isolation config'),
            CodexTransportError('codex_model_rerouted', 'model was rerouted'),
            CodexTransportError('codex_protocol_error', 'unsupported event type'),
            CodexTransportError('codex_request_failed', 'request failed', evidence={
                'native_events': [{'type': 'error', 'message': 'HTTP 403 Forbidden'}]}),
        ]
        for i, error in enumerate(errors):
            with self.subTest(error=getattr(error, 'code', None)):
                self.ledger.set_context('permanent-' + str(i))
                with patch.object(self.client, '_request', side_effect=error) as req, \
                        patch.object(self.client, '_wait') as wait:
                    with self.assertRaises(BackendError): self.call()
                    self.assertEqual(req.call_count, 1)
                    wait.assert_not_called()

    def test_identity_and_account_error_envelope_are_not_accepted(self):
        for i, payload in enumerate([
            {**REPLY, 'model': 'some-other-model'},
            {'model': 'some-other-model', 'output_text': '{}'},
            {**REPLY, 'output': [{'type': 'web_search_call'}]},
            {'error': {'message': '该令牌状态不可用', 'status': 401}},
            {'error': {'message': 'Quota exhausted', 'status': 429}},
        ]):
            with self.subTest(i=i):
                self.ledger.set_context('bad-payload-' + str(i))
                with patch.object(self.client, '_request', return_value=payload) as req, \
                        patch.object(self.client, '_wait') as wait:
                    with self.assertRaises(BackendError): self.call()
                    self.assertEqual(req.call_count, 1)
                    wait.assert_not_called()

    def test_cache_recovery_has_no_second_model_call(self):
        with patch.object(self.client, '_request', side_effect=[TimeoutError(), REPLY]), \
                patch.object(self.client, '_wait'):
            self.call()
        self.ledger.set_context('step-1')
        with patch.object(self.client, '_request', side_effect=AssertionError('must use cache')):
            self.assertEqual(self.call(), {'text': 'ok'})
        self.assertEqual(len(self.rows()), 2)
        self.assertEqual(self.ledger.used, 14)

    def test_user_stop_during_backoff_terminates_without_next_request(self):
        def stop(delay):
            (self.root / 'STOP_REQUESTED.json').write_text('{}')
            ResponsesBackend._wait(self.client, 0.01)
        with patch.object(self.client, '_request', side_effect=TimeoutError()) as req, \
                patch.object(self.client, '_wait', side_effect=stop):
            with self.assertRaises(StopRequested): self.call()
            self.assertEqual(req.call_count, 1)

    def test_heartbeat_reports_role_request_elapsed_and_no_advance(self):
        self.client.recovery['heartbeat_seconds'] = 0.01  # Internal unit-only injection.
        def slow_reply(body):
            time.sleep(0.035)
            return REPLY
        output = io.StringIO()
        with patch.object(self.client, '_request', side_effect=slow_reply), \
                contextlib.redirect_stdout(output):
            self.call()
        text = output.getvalue()
        self.assertIn('[waiting response] R_DEFENSE / gpt-5.6-sol', text)
        self.assertIn('请求=', text)
        self.assertIn('已等待', text)
        self.assertIn('法律状态未推进', text)


class NativeEventTests(unittest.TestCase):
    def setUp(self):
        self.cli = CodexTransport()
        self.cli._features = {'view_image': 'stable', 'code_mode_host': 'experimental',
                              'skip_host_skill_discovery': 'experimental'}

    def notice(self, message, target=None):
        return self.cli._event({'type': 'item.completed', 'item': {
            'type': 'error', 'id': 'notice-1', 'message': message}},
            target if target is not None else state())

    def test_three_known_notices_are_not_tool_calls(self):
        messages = [CODE_MODE_NOTICE, LEGACY_VIEW_IMAGE_NOTICE,
                    'Under-development features enabled: skip_host_skill_discovery. '
                    'Under-development features are incomplete and may behave unpredictably. '
                    'To suppress this warning, set suppress_unstable_features_warning = true.']
        target = state()
        for message in messages: self.notice(message, target)
        self.assertEqual(len(target['diagnostics']), 3)
        self.assertEqual(target['completed_turns'], 0)

    def test_ignored_capability_warning_needs_effective_disable(self):
        self.cli._features = {}
        for message in [LEGACY_VIEW_IMAGE_NOTICE, CODE_MODE_NOTICE]:
            with self.assertRaises(CodexTransportError) as error: self.notice(message)
            self.assertEqual(error.exception.code, 'codex_notice_requires_review')

    def test_other_ignored_config_is_not_whitelisted(self):
        with self.assertRaises(CodexTransportError) as error:
            self.notice(LEGACY_VIEW_IMAGE_NOTICE.replace('tools.view_image', 'sandbox_mode'))
        self.assertEqual(error.exception.code, 'codex_notice_requires_review')

    def test_actual_tool_event_and_model_reroute_still_stop(self):
        target = state(); target.update(thread_started=True, turns_started=1)
        with self.assertRaises(CodexTransportError) as error:
            self.cli._event({'type': 'item.started', 'item': {
                'id': 'tool', 'type': 'command_execution', 'command': 'ls'}}, target)
        self.assertEqual(error.exception.code, 'codex_tool_use_blocked')
        with self.assertRaises(CodexTransportError) as error:
            self.notice('Model rerouted: requested model unavailable')
        self.assertEqual(error.exception.code, 'codex_model_rerouted')

    def test_malformed_jsonl_has_retryable_error_without_any_api(self):
        with tempfile.TemporaryDirectory() as directory:
            target = state()
            with self.assertRaises(CodexTransportError) as error:
                self.cli._run([sys.executable, '-c', 'print("not-json")'], '',
                              directory, 'fixture', target)
            self.assertEqual(error.exception.code, 'codex_event_json_invalid')
            self.assertTrue(target['_process_terminated'])

    def test_cli_deadline_cancels_process_with_short_offline_test_override(self):
        with tempfile.TemporaryDirectory() as directory:
            target = state()
            self.cli.timeout = 0.03
            started = time.monotonic()
            with self.assertRaises(CodexTransportError) as error:
                self.cli._run([sys.executable, '-c', 'import time; time.sleep(10)'],
                              '', directory, 'fixture', target)
            self.assertEqual(error.exception.code, 'codex_timeout')
            self.assertTrue(target['_process_terminated'])
            self.assertLess(time.monotonic() - started, 2)


if __name__ == '__main__':
    unittest.main()
