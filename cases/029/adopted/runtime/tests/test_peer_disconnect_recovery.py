"""Offline checks for the separately authorized peer-disconnect extension."""
import http.client
import unittest
import urllib.error
from unittest import mock

from engine import llm, timeout_recovery as recovery
from scoring import formal
import recover_transport_action
import test_authorized_timeout_retry as base


class PeerDisconnectTests(unittest.TestCase):
    setUp = base.AuthorizedTimeoutTests.setUp
    backend = base.AuthorizedTimeoutTests.backend
    payload = base.AuthorizedTimeoutTests.payload
    call = base.AuthorizedTimeoutTests.call
    timeout = base.AuthorizedTimeoutTests.timeout

    def grant(self):
        p = self.run / 'transport_recovery/authorization.json'
        value = recovery.read(p)
        value['allow_unknown_peer_disconnect_retry'] = True
        llm.atomic(p, value)

    def reset(self, backend):
        backend._last_transport = {'elapsed_seconds': 17.685411, 'phase': 'connect_or_headers'}
        raise urllib.error.URLError(ConnectionResetError(104, 'Connection reset by peer'))

    def test_peer_reset_remains_blocked_without_separate_grant(self):
        b = self.backend()
        b._request = mock.Mock(side_effect=lambda body: self.reset(b))
        with self.assertRaises(llm.BackendError):
            self.call(b)
        b._request.assert_called_once()
        b._wait.assert_not_called()
        self.assertTrue((self.run / 'unknown_dispatch.json').exists())

    def test_authorized_peer_reset_retries_identical_action_and_commits_once(self):
        self.grant()
        b = self.backend()
        bodies = []
        def request(body):
            bodies.append(llm.canonical(body))
            if len(bodies) == 1:
                self.reset(b)
            b._last_transport = {}
            return self.payload()
        b._request = request
        result = self.call(b)
        self.assertEqual(result['text'], '{"action":"illegal_but_schema_valid"}')
        rows = list(formal.rows(self.run / 'call_attempts.jsonl'))
        self.assertEqual([row['attempt'] for row in rows], [1, 2])
        self.assertEqual(rows[0]['retry_kind'], 'authorized_peer_disconnect')
        self.assertEqual(len(set(bodies)), 1)
        self.assertEqual(len({row['request_hash'] for row in rows}), 1)
        self.assertEqual(len(list((self.run / 'call_cache').glob('*.json'))), 1)
        again = self.backend()
        again._request = mock.Mock(side_effect=AssertionError('committed_action_resampled'))
        self.assertEqual(self.call(again), result)
        again._request.assert_not_called()

    def test_disconnect_timeout_and_incomplete_read_then_success(self):
        self.grant()
        b = self.backend()
        attempts = []
        def request(body):
            attempts.append(llm.canonical(body))
            if len(attempts) == 1:
                self.reset(b)
            if len(attempts) == 2:
                self.timeout(b)
            if len(attempts) == 3:
                b._last_transport = {'elapsed_seconds': 5, 'phase': 'reading_body'}
                raise http.client.IncompleteRead(b'partial', 500)
            b._last_transport = {}
            return self.payload()
        b._request = request
        self.call(b)
        rows = list(formal.rows(self.run / 'call_attempts.jsonl'))
        self.assertEqual([row.get('retry_kind') for row in rows],
            ['authorized_peer_disconnect', 'authorized_read_timeout', 'authorized_peer_disconnect', None])
        self.assertEqual(len(set(attempts)), 1)
        self.assertEqual(b._wait.call_count, 3)

    def test_restart_after_peer_reset_preserves_attempt_and_backoff(self):
        self.grant()
        b = self.backend()
        b._request = lambda body: self.reset(b)
        b._wait = mock.Mock(side_effect=KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.call(b)
        pending = recovery.read(self.run / 'transport_recovery/pending_retry.json')
        self.assertEqual(pending['retry_kind'], 'authorized_peer_disconnect')
        again = self.backend()
        again._request = mock.Mock(return_value=self.payload())
        self.call(again)
        self.assertEqual([row['attempt'] for row in formal.rows(self.run / 'call_attempts.jsonl')], [1, 2])
        self.assertTrue(again._wait.called)

    def test_other_errors_and_early_timeout_still_do_not_qualify(self):
        self.grant()
        record = {'ok': False, 'transport': 'http', 'dispatch_attempted': True,
            'request_timeout_seconds': 600, 'request_state_advanced': False,
            'error_code': 'unknown_dispatch_requires_reconciliation', 'exception_type': 'URLError',
            'detail': 'Connection reset by peer', 'transport_timing': {'elapsed_seconds': 17.68}}
        self.assertEqual(recovery.retry_kind(self.run, record), 'authorized_peer_disconnect')
        for code in ('403', '401', 'provider_blocked', 'schema_mismatch', 'response_validation_stalled'):
            self.assertIsNone(recovery.retry_kind(self.run, {**record, 'error_code': code}))
        self.assertIsNone(recovery.retry_kind(self.run, {**record, 'exception_type': 'TimeoutError',
            'detail': 'The read operation timed out'}))
        self.assertIsNone(recovery.retry_kind(self.run, {**record, 'detail': 'certificate verification failed'}))

    def test_secondary_grant_preserves_primary_policy_record(self):
        primary = self.run / 'transport_recovery/authorization.json'
        auth = recovery.read(primary)
        llm.atomic(primary, {**auth, 'policy_sha256': 'older-frozen-policy'})
        before = primary.read_bytes()
        self.assertFalse(recovery.authorized(self.run))
        specific = self.run / 'transport_recovery/authorizations' / (recovery.POLICY_SHA256 + '.json')
        llm.atomic(specific, {**auth, 'allow_unknown_peer_disconnect_retry': True})
        self.assertTrue(recovery.authorized(self.run))
        self.assertEqual(primary.read_bytes(), before)

    def test_helper_replays_exact_saved_slot_without_advancing_court_state(self):
        b = self.backend()
        b.ledger.set_context('step-7')
        b.ledger.ordinal = 3
        b._request = lambda body: self.reset(b)
        with self.assertRaises(llm.BackendError):
            self.call(b)
        pending = recovery.read(self.run / 'unknown_dispatch.json')
        self.assertEqual(pending['slot'], 'step-7/4')
        state = self.run / 'state.json'
        state.write_text('{"stage":"original_court_state"}')
        before = state.read_bytes()
        self.grant()
        with mock.patch.dict(llm.os.environ, {'PACKY_API_KEY': 'offline-fixture',
                'PACKY_BASE_URL': b.base, 'LEGAL_PACKY_TRANSPORT': 'http'}), \
                mock.patch.object(llm.ResponsesBackend, '_request', return_value=self.payload()) as request:
            accepted = recover_transport_action.execute_saved_action(self.run, pending['request_hash'])
        request.assert_called_once()
        self.assertEqual(accepted['record']['slot'], 'step-7/4')
        self.assertEqual(accepted['record']['attempt'], 2)
        self.assertEqual(state.read_bytes(), before)
        self.assertEqual(len(list((self.run / 'call_cache').glob('*.json'))), 1)
        with mock.patch.dict(llm.os.environ, {'PACKY_API_KEY': 'offline-fixture',
                'PACKY_BASE_URL': b.base, 'LEGAL_PACKY_TRANSPORT': 'http'}), \
                mock.patch.object(llm.ResponsesBackend, '_request', side_effect=AssertionError('crash_recovery_resampled')):
            recovered = recover_transport_action.execute_saved_action(self.run, pending['request_hash'])
        self.assertEqual(recovered, accepted)
        self.assertEqual(len(list(formal.rows(self.run / 'usage_ledger.jsonl'))), 2)


if __name__ == '__main__':
    unittest.main()
