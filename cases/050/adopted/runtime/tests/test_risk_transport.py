"""Focused synthetic regressions for launch risk, retry and provider capacity."""
from __future__ import annotations

import contextlib
import io
import json
import multiprocessing
import os
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import risk_gate
from engine import llm, provider_capacity


class SimulationLimit(BaseException):
    pass


class Ledger:
    def __init__(self, path):
        self.path = path / "usage.jsonl"
        self.run_dir = path / "run"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.ordinal = 0
        self.records = []

    def next_slot(self):
        self.ordinal += 1
        return "synthetic/" + str(self.ordinal)

    def exhausted(self):
        return False

    def add(self, **record):
        self.records.append(record)


def _persist_worker(state, barrier, queue, index):
    risk_gate.STATE = Path(state)
    barrier.wait(timeout=15)
    try:
        case = risk_gate.persist_exclusion("998", "provider_blocked", "synthetic_" + str(index), "packy")
        hold = risk_gate.persist_account_hold("packy", "synthetic_" + str(index))
        queue.put((case["reason"], hold["reason"]))
    except Exception as error:
        queue.put(("error", type(error).__name__))


def _capacity_worker(state, barrier, counters, guard):
    risk_gate.STATE = Path(state)
    barrier.wait(timeout=15)
    with provider_capacity.provider_slot("packy", lambda: None):
        with guard:
            counters[0] += 1
            counters[1] = max(counters[0], counters[1])
        time.sleep(0.15)
        with guard:
            counters[0] -= 1


class RiskTransportTests(unittest.TestCase):
    def test_mixed_case_refusal_and_disabled_token_persist_independently(self):
        diagnostic = {"http_status": 401, "message": "This token has been disabled. This request was rejected for safety."}
        result = risk_gate.register_provider_failure("998", "packy", diagnostic, binding_id="binding-one")
        self.assertEqual(result, "provider_blocked")
        self.assertEqual(risk_gate.exclusion("998")["reason"], "explicit_provider_safety_refusal")
        self.assertEqual(risk_gate.effective_hold("997","packy",binding_id="binding-one")["reason"], "provider_token_disabled")
        self.assertIsNone(risk_gate.account_hold("packy"))

    def test_real_transport_checks_binding_before_http_or_cli(self):
        for transport in ("http","codex_cli"):
            with self.subTest(transport=transport):
                backend = self.backend("binding-"+transport)
                backend.transport = transport
                backend.credential_binding_id = "managed-fixture"
                refusal = risk_gate.DispatchBlocked("blocked_dependency", "service_authorization_unverified")
                with mock.patch("launch_gate.require_transport_binding", side_effect=refusal, create=True) as gate:
                    with self.assertRaises(risk_gate.DispatchBlocked):
                        backend._request({"model":"fixture"})
                gate.assert_called_once_with("998","packy","managed-fixture", backend.base, transport)

    def test_offline_only_screen_waits_for_independent_clearance(self):
        self.write_screening("approved_offline_content_only")
        backend=self.backend()
        block=risk_gate.DispatchBlocked("blocked_dependency","content_clearance_unverified")
        backend._request=mock.Mock(return_value=self.payload())
        with mock.patch("launch_gate.require_content_clearance",side_effect=block,create=True):
            with self.assertRaisesRegex(risk_gate.DispatchBlocked,"content_clearance_unverified"):
                self.call(backend)
        backend._request.assert_not_called()
        self.assertIsNone(risk_gate.exclusion("998"))
        with mock.patch("launch_gate.require_content_clearance",create=True) as cleared:
            self.assertEqual(self.call(backend)["text"],"ok")
            cleared.assert_called_with("998")

    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="court-risk-test-")))
        self.screening = self.root / "screening.json"
        self.write_screening("approved")
        self.stack.enter_context(mock.patch.object(risk_gate, "STATE", self.root / "risk"))
        self.stack.enter_context(mock.patch.object(risk_gate, "FROZEN_ACCOUNT_HOLDS", self.root / "frozen_holds"))
        self.stack.enter_context(mock.patch.object(risk_gate, "SCREENING", self.screening))
        self.stack.enter_context(mock.patch.dict(os.environ, {"COURT_CASE_ID": "998"}))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        for name in ("socket.socket.connect", "socket.socket.connect_ex", "socket.create_connection", "urllib.request.urlopen"):
            self.stack.enter_context(mock.patch(name, side_effect=AssertionError("External network prohibited")))

    def write_screening(self, status):
        self.screening.write_text(json.dumps({"cases": {"998": {
            "status": status, "dispatch_allowed": status == "approved", "reason": "synthetic"
        }, "043": {"status": "skipped_risk", "dispatch_allowed": False}}}))

    def backend(self, folder="request", provider="packy"):
        backend = llm.ResponsesBackend.__new__(llm.ResponsesBackend)
        backend.provider = provider
        backend.model = "synthetic-model"
        backend.effort = "high"
        backend.role = "candidate"
        backend.key = "synthetic-noncredential"
        backend.base = "https://synthetic.invalid/v1"
        backend.transport = "http"
        backend.store = False
        backend.max_output_tokens = 128
        backend.timeout = 600
        backend.recovery = dict(llm.RECOVERY_DEFAULTS)
        backend.ledger = Ledger(self.root / folder)
        backend._wait = lambda delay: None
        return backend

    @staticmethod
    def call(backend):
        return backend.call("Return a synthetic acknowledgement.", "Synthetic fixture.", role="candidate")

    @staticmethod
    def payload():
        return {"id": "synthetic-response", "model": "synthetic-model", "status": "completed",
                "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}, "output_text": "ok"}

    def test_risk_is_sticky_across_backend_restart_and_screening_change(self):
        self.write_screening("skipped_risk")
        for attempt in range(3):
            backend = self.backend("risk-" + str(attempt))
            backend._request = mock.Mock(side_effect=AssertionError("Risk case dispatched"))
            with self.assertRaises(risk_gate.DispatchBlocked):
                self.call(backend)
            backend._request.assert_not_called()
            self.write_screening("approved")
        record = risk_gate.exclusion("998")
        self.assertIsNone(record["score"])
        self.assertTrue(record["exclude_from_aggregate"])

    def test_screened_case_never_dispatches(self):
        os.environ["COURT_CASE_ID"] = "043"
        backend = self.backend()
        backend._request = mock.Mock(side_effect=AssertionError("Permanent exclusion dispatched"))
        with self.assertRaises(risk_gate.DispatchBlocked):
            self.call(backend)
        backend._request.assert_not_called()

    def test_account_hold_during_backoff_stops_every_retry_and_restart(self):
        backend = self.backend()
        backend._request = mock.Mock(side_effect=ConnectionRefusedError("synthetic connection refused"))
        backend._wait = lambda delay: risk_gate.persist_account_hold("packy", "synthetic safety restriction")
        with self.assertRaises(risk_gate.DispatchBlocked):
            self.call(backend)
        self.assertEqual(backend._request.call_count, 1)
        for index in range(2):
            restarted = self.backend("restart-" + str(index))
            restarted._request = mock.Mock(side_effect=AssertionError("Held provider dispatched"))
            with self.assertRaises(risk_gate.DispatchBlocked):
                self.call(restarted)
            restarted._request.assert_not_called()

    def test_case_exclusion_during_backoff_stops_retry(self):
        backend = self.backend()
        backend._request = mock.Mock(side_effect=ConnectionRefusedError("synthetic connection refused"))
        backend._wait = lambda delay: risk_gate.persist_exclusion("998", "provider_blocked", "synthetic refusal")
        with self.assertRaises(risk_gate.DispatchBlocked):
            self.call(backend)
        self.assertEqual(backend._request.call_count, 1)

    def test_structured_refusal_is_one_dispatch_even_with_output_text(self):
        backend = self.backend()
        payload = self.payload()
        payload["output"] = [{"type": "message", "content": [{"type": "refusal", "refusal": "Synthetic refusal"}]}]
        backend._request = mock.Mock(side_effect=[payload, SimulationLimit()])
        with self.assertRaises(llm.BackendError) as caught:
            self.call(backend)
        self.assertEqual(caught.exception.code, "provider_blocked")
        self.assertEqual(backend._request.call_count, 1)
        self.assertEqual(risk_gate.exclusion("998")["status"], "provider_blocked")
        with self.assertRaises(risk_gate.DispatchBlocked):
            self.call(self.backend("restart"))

    def test_http_refusal_and_account_hold_persist_before_slot_release(self):
        for index, (status, diagnostic, hold) in enumerate((
            (403, "request was rejected for safety", False),
            (403, "account suspended due to safety policy", True),
            (429, "content_policy_violation", False),
        )):
            with self.subTest(status=status, hold=hold), mock.patch.object(risk_gate, "STATE", self.root / ("http-risk-" + str(index))):
                backend = self.backend("http-" + str(index))
                error = urllib.error.HTTPError("https://synthetic.invalid", status, "Synthetic error", {},
                    io.BytesIO(json.dumps({"error": {"message": diagnostic}}).encode()))
                backend._request = mock.Mock(side_effect=[error, SimulationLimit()])
                with self.assertRaises(llm.BackendError) as caught:
                    self.call(backend)
                self.assertEqual(caught.exception.code, "provider_blocked")
                self.assertEqual(backend._request.call_count, 1)
                if hold:
                    self.assertIsNone(risk_gate.exclusion("998"))
                else:
                    self.assertEqual(risk_gate.exclusion("998")["status"], "provider_blocked")
                self.assertEqual(risk_gate.account_hold("packy") is not None, hold)
                with self.assertRaises(risk_gate.DispatchBlocked):
                    self.call(self.backend("http-restart-" + str(index)))

    def test_401_is_sticky_for_binding_without_content_or_account_hold(self):
        for index, (diagnostic,reason) in enumerate((
                ("unauthorized","provider_authentication_failed"),
                ("This token has been disabled for a content policy violation.","provider_token_disabled"))):
            with self.subTest(reason=reason), mock.patch.object(risk_gate,"STATE",self.root/("auth-"+str(index))):
                backend=self.backend("auth-initial-"+str(index))
                backend.credential_binding_id="test-managed-binding"
                backend._request=mock.Mock(side_effect=urllib.error.HTTPError("https://synthetic.invalid",401,"Unauthorized",{},
                    io.BytesIO(json.dumps({"error":{"message":diagnostic}}).encode())))
                with self.assertRaisesRegex(risk_gate.DispatchBlocked,reason):
                    self.call(backend)
                self.assertEqual(backend._request.call_count,1)
                self.assertIsNone(risk_gate.account_hold("packy"))
                self.assertIsNone(risk_gate.exclusion("998"))
                self.assertFalse((backend.ledger.run_dir/"inflight_request.json").exists())
                with self.assertRaisesRegex(risk_gate.DispatchBlocked,reason):
                    self.call(backend)
                self.assertEqual(backend._request.call_count,1)

    def test_filtered_incomplete_response_is_not_retried(self):
        backend = self.backend()
        payload = {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}}
        backend._request = mock.Mock(side_effect=[payload, SimulationLimit()])
        with self.assertRaises(llm.BackendError) as caught:
            self.call(backend)
        self.assertEqual(caught.exception.code, "provider_blocked")
        self.assertEqual(backend._request.call_count, 1)

    def test_provider_sensitive_content_code_is_not_retried(self):
        backend = self.backend()
        backend._request = mock.Mock(side_effect=[{"error": {"code": "SensitiveContentDetected"}}, SimulationLimit()])
        with self.assertRaises(llm.BackendError) as caught:
            self.call(backend)
        self.assertEqual(caught.exception.code, "provider_blocked")
        self.assertEqual(backend._request.call_count, 1)

    def test_known_pre_dispatch_network_failure_retries_same_request(self):
        backend = self.backend()
        backend._request = mock.Mock(side_effect=[ConnectionRefusedError("synthetic refused"), self.payload()])
        self.assertEqual(self.call(backend)["text"], "ok")
        calls = backend._request.call_args_list
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.assertFalse((backend.ledger.run_dir / "unknown_dispatch.json").exists())

    def test_invalid_http_reply_is_terminal_for_that_request_across_restarts(self):
        schema = {"type": "object", "required": ["amount"], "properties": {"amount": {"type": "number"}}}
        for index, (updates, alternatives, expected) in enumerate((
            ({"output_text": "{"}, {"output_text": "[bad"}, "invalid_json"),
            ({"output_text": "{}"}, {"output_text": '{"amount":false}'}, "schema_mismatch"),
            ({"output_text": ""}, {"output_text": " "}, "empty_response"),
            ({"status": "incomplete"}, {"status": "in_progress"}, "incomplete_output"),
            ({"usage": {}}, {"usage": {"total_tokens": True}}, "usage_missing"),
            ({"id": ""}, {"model": ""}, "invalid_response_receipt"),
            ({"error": {"type": "unclassified", "message": "a"}},
             {"error": {"type": "unclassified", "message": "b"}}, "provider_response_error"),
        )):
            folder = "complete-invalid-" + str(index)
            request = mock.Mock(side_effect=[{**self.payload(), **updates}, {**self.payload(), **alternatives}, SimulationLimit()])
            for restart in range(2):
                backend = self.backend(folder)
                backend._request = request
                with self.subTest(expected=expected, restart=restart), self.assertRaises(llm.BackendError) as failure:
                    backend.call("Return synthetic JSON.", "Synthetic fixture.", schema=schema)
                self.assertEqual(failure.exception.code, expected)
            self.assertEqual(request.call_count, 1)
            record = json.loads((backend.ledger.run_dir / "call_attempts.jsonl").read_text())
            self.assertTrue(record["terminal_response"])
            if "usage" not in updates:
                self.assertEqual(record["total_tokens"], 2)

    def test_explicit_capacity_error_envelope_recovers(self):
        backend = self.backend()
        backend._request = mock.Mock(side_effect=[{"error": {"code": "service_unavailable"}}, self.payload()])
        self.assertEqual(self.call(backend)["text"], "ok")
        first, second = backend.ledger.records
        self.assertEqual(first["retry_kind"], "provider_error_envelope")
        self.assertFalse(first["terminal_response"])
        self.assertTrue(second["ok"])

    def test_ambiguous_network_failure_stays_blocked_after_repeated_restart(self):
        for index, error in enumerate((TimeoutError("synthetic timeout"), urllib.error.URLError(TimeoutError("synthetic timeout")))):
            folder = "unknown-" + str(index)
            backend = self.backend(folder)
            backend._request = mock.Mock(side_effect=[error, SimulationLimit()])
            with self.assertRaises(llm.BackendError) as caught:
                self.call(backend)
            self.assertEqual(caught.exception.code, "unknown_dispatch_requires_reconciliation")
            self.assertEqual(backend._request.call_count, 1)
            for _ in range(2):
                restarted = self.backend(folder)
                restarted._request = mock.Mock(side_effect=AssertionError("Unknown request resent"))
                with self.assertRaises(llm.BackendError) as caught:
                    self.call(restarted)
                self.assertEqual(caught.exception.code, "unknown_dispatch_requires_reconciliation")
                restarted._request.assert_not_called()

    def test_unsettled_inflight_is_sticky_without_cache(self):
        backend = self.backend()
        llm.atomic(backend.ledger.run_dir / "inflight_request.json", {"request_hash": "synthetic-pending"})
        backend._request = mock.Mock(side_effect=AssertionError("Unsettled request resent"))
        for _ in range(2):
            with self.assertRaises(llm.BackendError) as caught:
                self.call(backend)
            self.assertEqual(caught.exception.code, "unknown_dispatch_requires_reconciliation")
        backend._request.assert_not_called()

    def test_capacity_wait_checks_new_account_hold(self):
        capacity = provider_capacity.Capacity("packy")
        capacity.throttle(5)
        backend = self.backend()
        backend._request = mock.Mock(side_effect=AssertionError("Held provider dispatched"))
        def during_wait(delay):
            risk_gate.persist_account_hold("packy", "synthetic safety restriction")
        with mock.patch.object(provider_capacity.time, "sleep", side_effect=during_wait):
            with self.assertRaises(risk_gate.DispatchBlocked):
                self.call(backend)
        backend._request.assert_not_called()

    def test_capacity_throttle_and_bounded_recovery(self):
        capacity = provider_capacity.Capacity("packy")
        now = time.time()
        with mock.patch.object(provider_capacity.time, "time", return_value=now):
            capacity.throttle(30)
        state = json.loads(capacity.path.read_text())
        self.assertEqual(state["limit"], 1)
        self.assertGreaterEqual(state["cooldown_until"], now + 30)
        with mock.patch.object(provider_capacity.time, "time", return_value=now + 31):
            for _ in range(4):
                capacity.success()
        self.assertEqual(json.loads(capacity.path.read_text())["limit"], 2)

    def test_exclusions_and_account_holds_are_sticky_across_processes(self):
        context = multiprocessing.get_context("spawn")
        barrier = context.Barrier(6)
        queue = context.Queue()
        processes = [context.Process(target=_persist_worker, args=(str(risk_gate.STATE), barrier, queue, index)) for index in range(6)]
        for process in processes:
            process.start()
        rows = [queue.get(timeout=20) for _ in processes]
        for process in processes:
            process.join(timeout=20)
            self.assertEqual(process.exitcode, 0)
        self.assertEqual(len(set(rows)), 1)
        self.assertNotEqual(rows[0][0], "error")
        events = [json.loads(line) for line in (risk_gate.STATE / "audit.jsonl").read_text().splitlines()]
        self.assertEqual(sum(row["event"] == "case_excluded" for row in events), 1)
        self.assertEqual(sum(row["event"] == "account_hold" for row in events), 1)

    def test_two_processes_can_dispatch_while_provider_never_exceeds_two(self):
        context = multiprocessing.get_context("spawn")
        barrier = context.Barrier(4)
        counters = context.Array("i", [0, 0])
        guard = context.Lock()
        processes = [context.Process(target=_capacity_worker, args=(str(risk_gate.STATE), barrier, counters, guard)) for _ in range(4)]
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=20)
            self.assertEqual(process.exitcode, 0)
        self.assertEqual(counters[0], 0)
        self.assertEqual(counters[1], 2)


if __name__ == "__main__":
    unittest.main()
