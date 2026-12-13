"""No-network checks of response attribution and semantic no-progress termination."""
import io
import json
import unittest
import urllib.error

import risk_gate
from engine import llm
import test_risk_transport


class DispatchEvidenceTests(unittest.TestCase):
    setUp = test_risk_transport.RiskTransportTests.setUp
    write_screening = test_risk_transport.RiskTransportTests.write_screening
    backend = test_risk_transport.RiskTransportTests.backend

    def test_authentication_error_is_not_content_refusal(self):
        backend = self.backend()
        calls = []
        def request(body):
            calls.append(True)
            raise urllib.error.HTTPError('https://synthetic.invalid', 401, 'Unauthorized', {},
                io.BytesIO(b'{"error":{"code":"invalid_api_key","message":"Invalid key. See safety policy documentation."}}'))
        backend._request = request
        with self.assertRaises(llm.BackendError):
            backend.call('Return a value.', 'Synthetic safe input.')
        self.assertEqual(len(calls), 1)
        self.assertIsNone(risk_gate.exclusion('998'))
        self.assertIsNone(risk_gate.account_hold('packy'))
        record = backend.ledger.records[-1]
        self.assertEqual(record['error_code'], '401')
        self.assertTrue(record['provider_response_received'])
        self.assertEqual(record['dispatch_state'], 'response_received')

    def test_connection_refused_is_not_a_provider_response(self):
        backend = self.backend()
        calls = []
        def request(body):
            calls.append(True)
            if len(calls) == 1:
                raise ConnectionRefusedError('synthetic')
            return {'id': 'synthetic', 'model': backend.model, 'status': 'completed', 'output_text': 'ok',
                    'usage': {'input_tokens': 1, 'output_tokens': 1, 'total_tokens': 2}}
        backend._request = request
        backend.call('Return a value.', 'Synthetic safe input.')
        failure, success = backend.ledger.records
        self.assertTrue(failure['dispatch_attempted'])
        self.assertFalse(failure['provider_response_received'])
        self.assertEqual(failure['dispatch_state'], 'request_not_sent')
        self.assertTrue(success['provider_response_received'])

    def test_repeated_invalid_response_terminates_and_restart_does_not_resend(self):
        backend = self.backend()
        calls = []
        def request(body):
            calls.append(True)
            return {'id': 'synthetic-' + str(len(calls)), 'model': backend.model, 'status': 'completed',
                    'output_text': '{}', 'usage': {'input_tokens': 1, 'output_tokens': 1, 'total_tokens': 2}}
        backend._request = request
        schema = {'type': 'object', 'properties': {'answer': {'type': 'string'}}, 'required': ['answer']}
        with self.assertRaisesRegex(llm.BackendError, 'response_validation_stalled'):
            backend.call('Return a value.', 'Synthetic safe input.', schema)
        self.assertEqual(len(calls), 2)
        self.assertIsNone(risk_gate.exclusion('998'))
        backend.ledger.ordinal = 0
        with self.assertRaisesRegex(llm.BackendError, 'response_validation_stalled'):
            backend.call('Return a value.', 'Synthetic safe input.', schema)
        self.assertEqual(len(calls), 2)

    def test_credential_scope_does_not_claim_confirmed_account_restriction(self):
        record = risk_gate.persist_account_hold('packy', 'historical_credential_safety_hold', provenance={
            'origin': 'history', 'restriction_scope': 'credential', 'account_restriction_confirmed': False})
        self.assertEqual(record['restriction_scope'], 'credential')
        self.assertFalse(record['provenance']['account_restriction_confirmed'])
        risk_gate.assert_runtime_allowed('998', 'ark')
        with self.assertRaises(risk_gate.DispatchBlocked):
            risk_gate.assert_runtime_allowed('998', 'packy')


if __name__ == '__main__':
    unittest.main()
