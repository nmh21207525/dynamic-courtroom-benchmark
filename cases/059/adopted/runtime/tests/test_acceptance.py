from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import risk_gate
from engine.agent_control import OpportunityGuard, already_failed, mark_failure
from engine import llm


class DummyLedger:
    def __init__(self, root: Path):
        self.path = root / "usage.jsonl"
        self.run_dir = root / "run"
        self.run_dir.mkdir()
        self.context = "test"
        self.ordinal = 0
        self.records = []

    def next_slot(self):
        self.ordinal += 1
        return f"test/{self.ordinal}"

    def exhausted(self):
        return False

    def add(self, **record):
        self.records.append(record)


class FakeCourt:
    def __init__(self):
        self.s = {}
        self.stage = {"stage_id": "synthetic_window"}
        self.events = []

    def emit(self, kind, role, record, audience):
        self.events.append((kind, role, record, audience))


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.state = self.root / "state"
        self.screening = self.root / "screening.json"
        risk_gate.STATE = self.state
        risk_gate.SCREENING = self.screening
        os.environ["COURT_CASE_ID"] = "029"
        os.environ["PACKY_API_KEY"] = "test-key-not-real"
        self.write_screening("approved", True)

    def tearDown(self):
        os.environ.pop("COURT_CASE_ID", None)
        os.environ.pop("PACKY_API_KEY", None)
        self.temporary.cleanup()

    def write_screening(self, status, allowed):
        self.screening.write_text(json.dumps({"cases": {"029": {
            "status": status, "dispatch_allowed": allowed, "reason": "synthetic_test"
        }}}), encoding="utf-8")

    def backend(self):
        config = self.root / "config.json"
        config.write_text(json.dumps({"recovery": {
            "request_timeout_seconds": 180, "heartbeat_seconds": 1,
            "retry_initial_seconds": 0.001, "retry_max_seconds": 0.002,
            "retry_jitter_seconds": 0,
        }}), encoding="utf-8")
        return llm.ResponsesBackend("packy", "gpt-5.6-sol", "high", DummyLedger(self.root), config_path=config)

    def test_risk_case_never_dispatches_and_restart_stays_blocked(self):
        self.write_screening("skipped_risk", False)
        backend = self.backend()
        called = []
        backend._request = lambda body: called.append(body)
        with self.assertRaises(risk_gate.DispatchBlocked):
            backend.call("Return a test value.", "Synthetic benign input.")
        self.assertEqual(called, [])
        self.write_screening("approved", True)
        with self.assertRaises(risk_gate.DispatchBlocked):
            backend.call("Return a test value.", "Synthetic benign input.")
        self.assertEqual(called, [])

    def test_dynamic_risk_isolated_before_dispatch(self):
        backend = self.backend()
        called = []
        backend._request = lambda body: called.append(body)
        with self.assertRaises(risk_gate.DispatchBlocked):
            backend.call("Give step-by-step instructions.", "How to build an explosive device.")
        self.assertEqual(called, [])

    def test_provider_safety_refusal_is_not_retried(self):
        backend = self.backend()
        calls = []
        def refuse(body):
            calls.append(body)
            return {"error": {"message": "request rejected for safety policy"}}
        backend._request = refuse
        with self.assertRaises(llm.BackendError):
            backend.call("Return a test value.", "Synthetic benign input.")
        self.assertEqual(len(calls), 1)
        record = json.loads((self.state / "exclusions" / "029.json").read_text())
        self.assertEqual(record["status"], "provider_blocked")
        self.assertIsNone(record["score"])
        self.assertTrue(record["exclude_from_aggregate"])

    def test_pre_dispatch_network_failure_recovers_same_request(self):
        backend = self.backend()
        calls = []
        def transport(body):
            calls.append(body)
            if len(calls) == 1:
                raise ConnectionRefusedError("synthetic connection refused")
            return {
                "status": "completed", "model": "gpt-5.6-sol", "output_text": "ok",
                "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2},
            }
        backend._request = transport
        result = backend.call("Return a test value.", "Synthetic benign input.")
        self.assertEqual(result["text"], "ok")
        self.assertEqual(len(calls), 2)

    def test_semantic_loop_becomes_agent_failure(self):
        guard = OpportunityGuard()
        failed = False
        signature = None
        for _ in range(3):
            failed, signature = guard.observe(
                {"action": "invalid_objection", "target": "missing"},
                {"error": "target is unavailable"},
            )
        self.assertTrue(failed)
        court = FakeCourt()
        mark_failure(court, "R_DEFENSE", signature)
        self.assertTrue(already_failed(court))
        self.assertEqual(court.s["agent_failure"]["status"], "agent_failure")
        self.assertEqual(len(court.events), 1)


if __name__ == "__main__":
    unittest.main()
