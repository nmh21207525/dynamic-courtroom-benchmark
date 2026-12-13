"""Offline tests: all network and Codex execution are mocked."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

import bridge


PACKY = "https://packy.invalid/v1/responses"
ARK = "https://ark.invalid/api/v3/responses"


def request(endpoint=PACKY, model="gpt-6-sol"):
    body = {"model": model, "instructions": "Keep the original instructions.",
            "input": "Original case text.", "reasoning": {"effort": "medium"},
            "max_output_tokens": 16384,
            "text": {"format": {"type": "json_schema", "strict": True,
                                "name": "action", "schema": {"type": "object"}}}}
    return urllib.request.Request(endpoint, data=json.dumps(body).encode(),
                                  headers={"Authorization": "Bearer test-packy-secret"}), body


def answer(model=None):
    return {"model": model, "status": "completed", "output_text": '{"action":"pass"}',
            "usage": {"input_tokens": 100, "output_tokens": 12, "total_tokens": 112}}


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.log = Path(self.temp.name) / "attempts.jsonl"
        self.env = patch.dict(os.environ, {"PACKY_BASE_URL": PACKY[:-10],
                              "ARK_BASE_URL": ARK[:-10],
                              "PACKY_API_KEY": "test-packy-secret", "ARK_API_KEY": "test-ark-secret"})
        self.env.start()
        self.http_patch = patch("urllib.request.urlopen")
        self.http = self.http_patch.start()
        self.b = bridge.Bridge(self.log, heartbeat=30)
        self.sleep = patch("bridge.time.sleep")
        self.sleep.start()

    def tearDown(self):
        self.b.uninstall()
        self.sleep.stop()
        self.http_patch.stop()
        self.env.stop()
        self.temp.cleanup()

    def rows(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_packy_exact_payload_and_native_usage(self):
        req, body = request()
        with patch("bridge.CodexTransport") as transport:
            transport.return_value.call.return_value = answer()
            with self.b.urlopen(req) as response:
                self.assertEqual(response.getcode(), 200)
                self.assertEqual(json.loads(response.read())["output_text"], '{"action":"pass"}')
            transport.return_value.call.assert_called_once_with(body)
            self.assertEqual(transport.call_args.kwargs["timeout"], 900)
        self.http.assert_not_called()
        completed = self.rows()[-1]
        self.assertEqual(completed["usage"], answer()["usage"])
        self.assertFalse(completed["model_observation"]["identity_verified"])
        self.assertNotIn("test-packy-secret", self.log.read_text())
        self.assertNotIn("Authorization", self.log.read_text())

    def test_ark_preserves_original_request_and_explicit_alias(self):
        req, body = request(ARK, "doubao-seed-evolving")
        self.http.return_value = io.BytesIO(json.dumps(answer("doubao-seed-evolving-latest-version")).encode())
        with self.b.urlopen(req, timeout=300) as response:
            self.assertEqual(json.loads(response.read())["status"], "completed")
        self.http.assert_called_once_with(req, data=None, timeout=900)
        self.assertEqual(json.loads(req.data), body)
        self.assertTrue(self.rows()[-1]["model_observation"]["known_seed_alias"])

    def test_other_url_delegated_unchanged(self):
        other = PACKY + "?alternate=yes"
        sentinel = object()
        self.http.return_value = sentinel
        self.assertIs(self.b.urlopen(other, data=b"x", timeout=7), sentinel)
        self.http.assert_called_once_with(other, data=b"x", timeout=7)
        self.assertFalse(self.log.exists())

    def test_429_retry_is_same_request_and_failed_usage_unknown(self):
        req, _ = request(ARK, "doubao-seed-evolving")
        self.http.side_effect = [urllib.error.HTTPError(ARK, 429, "busy", {}, io.BytesIO(b"capacity")),
                                 io.BytesIO(json.dumps(answer("doubao-seed-evolving")).encode())]
        self.b.urlopen(req).close()
        self.assertEqual(self.http.call_count, 2)
        rows = self.rows()
        self.assertEqual(len({r["request_sha256"] for r in rows}), 1)
        failed = next(r for r in rows if r["status"] == "failed")
        self.assertTrue(failed["usage_unknown"])
        self.assertIsNone(failed["usage"])

    def test_403_fatal_cannot_be_swallowed_as_lawyer_omission(self):
        req, _ = request(ARK, "doubao-seed-evolving")
        self.http.side_effect = urllib.error.HTTPError(ARK, 403, "denied", {}, io.BytesIO(b"quota test-ark-secret"))
        swallowed = False
        with self.assertRaises(bridge.TransportAbort):
            try:
                self.b.urlopen(req)
            except Exception:
                swallowed = True
        self.assertFalse(swallowed)
        self.assertEqual(self.http.call_count, 1)
        self.assertNotIn("test-ark-secret", self.log.read_text())

    def test_codex_native_403_redacted_and_not_retried(self):
        req, _ = request()
        error = bridge.CodexTransportError("codex_request_failed", "request failed", evidence={
            "native_events": [{"message": "unexpected status 403 Forbidden: test-packy-secret"}]})
        with patch("bridge.CodexTransport") as transport:
            transport.return_value.call.side_effect = error
            with self.assertRaises(bridge.TransportAbort):
                self.b.urlopen(req)
            self.assertEqual(transport.return_value.call.call_count, 1)
        self.assertEqual(self.rows()[-1]["http_status"], 403)
        self.assertNotIn("test-packy-secret", self.log.read_text())

    def test_model_mismatch_fatal_preserves_actual_usage(self):
        req, _ = request()
        with patch("bridge.CodexTransport") as transport:
            transport.return_value.call.return_value = answer("other-model")
            with self.assertRaises(bridge.TransportAbort) as caught:
                self.b.urlopen(req)
        self.assertEqual(caught.exception.code, "model_identity_mismatch")
        self.assertEqual(self.rows()[-1]["usage"], answer()["usage"])

    def test_tool_error_fatal_even_with_retryable_native_text(self):
        req, _ = request()
        with patch("bridge.CodexTransport") as transport:
            transport.return_value.call.side_effect = bridge.CodexTransportError("codex_tool_use_blocked", "HTTP 503 capacity")
            with self.assertRaises(bridge.TransportAbort):
                self.b.urlopen(req)
            self.assertEqual(transport.return_value.call.call_count, 1)

    def test_retry_exhaustion_bounded(self):
        req, _ = request()
        self.b.max_attempts = 3
        with patch("bridge.CodexTransport") as transport:
            transport.return_value.call.side_effect = bridge.CodexTransportError("codex_request_failed", "stream_disconnected")
            with self.assertRaises(bridge.TransportAbort):
                self.b.urlopen(req)
            self.assertEqual(transport.return_value.call.call_count, 3)

    def test_missing_usage_never_becomes_zero(self):
        req, _ = request()
        payload = answer()
        payload["usage"] = {}
        with patch("bridge.CodexTransport") as transport:
            transport.return_value.call.return_value = payload
            with self.assertRaises(bridge.TransportAbort) as caught:
                self.b.urlopen(req)
        self.assertEqual(caught.exception.code, "usage_missing")
        self.assertTrue(self.rows()[-1]["usage_unknown"])

    def test_install_uninstall_and_duplicate_guard(self):
        original = urllib.request.urlopen
        self.b.install()
        self.assertEqual(urllib.request.urlopen, self.b.urlopen)
        with self.assertRaises(RuntimeError):
            self.b.install()
        self.b.uninstall()
        self.assertIs(urllib.request.urlopen, original)

    def test_credentials_in_prompt_fatal_before_call(self):
        req, body = request()
        body["input"] = "test-packy-secret"
        req.data = json.dumps(body).encode()
        with patch("bridge.CodexTransport") as transport:
            with self.assertRaises(bridge.TransportAbort):
                self.b.urlopen(req)
            transport.assert_not_called()


if __name__ == "__main__":
    unittest.main()
