"""No-network checks for terminal conclusions and metadata-only supervision."""
from __future__ import annotations

import contextlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import diagnostics
import deliver
import risk_gate
import run_batch
import supervisor


class RootCauseAuditTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="court-root-cause-")))
        for module, name, value in ((run_batch, "ROOT", self.root), (supervisor, "ROOT", self.root),
                                    (diagnostics, "ROOT", self.root), (risk_gate, "STATE", self.root / "runtime_state")):
            self.stack.enter_context(mock.patch.object(module, name, value))
        self.stack.enter_context(mock.patch.object(run_batch, "STATE", self.root / "runtime_state" / "batch.json"))
        self.stack.enter_context(mock.patch.object(run_batch, "PROGRESS", self.root / "progress.json"))
        self.stack.enter_context(mock.patch.object(run_batch, "LOCK", self.root / "runtime_state" / "batch.lock"))
        self.stack.enter_context(mock.patch.object(supervisor, "STATE", self.root / "runtime_state" / "batch.json"))
        self.stack.enter_context(mock.patch.object(supervisor, "HEARTBEAT", self.root / "runtime_state" / "supervisor_heartbeat.json"))
        self.stack.enter_context(mock.patch.object(supervisor, "LOCK", self.root / "runtime_state" / "supervisor.lock"))
        self.stack.enter_context(mock.patch.object(run_batch, "verify", return_value={"version": "audit-freeze"}))
        self.stack.enter_context(mock.patch.object(supervisor, "verify", return_value={"version": "audit-freeze"}))
        self.stack.enter_context(mock.patch.object(run_batch, "package_case", return_value={"zip_verified": True, "delivery_kind": "exclusion_audit", "formal_evaluation_completed": False}))
        self.stack.enter_context(mock.patch.object(run_batch, "delivery_valid", return_value=True))
        self.stack.enter_context(mock.patch.object(run_batch, "build_aggregate"))
        for name in ("socket.socket.connect", "socket.create_connection", "urllib.request.urlopen"):
            self.stack.enter_context(mock.patch(name, side_effect=AssertionError("external network forbidden")))

    def state(self):
        cases = {}
        for case_id in run_batch.CASE_IDS:
            cases[case_id] = {"status": "waiting", "reason": None, "tasks": {
                name: {"status": "waiting"} for name in run_batch.RUNS}, "zip_verified": False}
        return {"freeze_version": "audit-freeze", "mock": False, "selected_cases": ["029"], "cases": cases}

    def test_diagnostic_redacts_error_and_tracks_first_last_observation(self):
        first = diagnostics.observe(case_id="029", run_name="gpt_r1", failure_type="environment_failure",
                                    phase="court", error=RuntimeError("secret answer text"), source_path=self.root,
                                    freeze_version="audit-freeze", recoverability="no_automatic_retry")
        second = diagnostics.observe(case_id="029", run_name="gpt_r1", failure_type="environment_failure",
                                     phase="court", error=RuntimeError("secret answer text"), source_path=self.root,
                                     freeze_version="audit-freeze", recoverability="no_automatic_retry")
        self.assertEqual(first["diagnostic_id"], second["diagnostic_id"])
        self.assertEqual(second["observations"], 2)
        saved = json.loads((self.root / second["diagnostic_path"]).read_text())
        self.assertNotIn("secret answer text", json.dumps(saved))
        self.assertEqual(saved["external_requests"], 0)

    def test_exclusion_is_terminal_and_supervisor_emits_reason_and_zip(self):
        state = self.state()
        run_batch.atomic(run_batch.STATE, state)
        risk_gate.persist_exclusion("029", "provider_blocked", "historical_packy_hold", "packy")
        with mock.patch.object(run_batch, "lock_held", return_value=False), mock.patch.object(supervisor.run_batch, "lock_held", return_value=False):
            record = supervisor.cycle(1, False, ("029",))
        self.assertEqual(record["case_conclusions"]["029"]["status"], "provider_blocked")
        self.assertEqual(record["case_conclusions"]["029"]["reason"], "historical_packy_hold")
        self.assertTrue(run_batch.read_state()["cases"]["029"]["zip_verified"])
        self.assertEqual(record["case_conclusions"]["029"]["execution_status"], "not_started")
        self.assertEqual(record["blocked_cases"]["029"]["provider_scope"], "packy")

    def test_unstarted_tasks_have_no_false_receipts(self):
        state = self.state()
        run_batch.atomic(run_batch.STATE, state)
        self.assertEqual(run_batch.task_snapshot("029", "gpt_r1", False)["execution_status"], "not_started")
        self.assertIsNone(run_batch.task_snapshot("029", "gpt_r1", False)["receipts"])

    def test_credential_scope_survives_supervisor_conclusion(self):
        state = self.state()
        risk_gate.persist_exclusion("029", "provider_blocked", "historical_credential_scope_unverified", "packy",
            provenance={"restriction_scope": "credential", "account_restriction_confirmed": False})
        run_batch.refresh_case(state, "029", False)
        self.assertEqual(state["cases"]["029"]["terminal_conclusion"]["provider_scope"], "credential")
        self.assertIsNone(state["cases"]["029"]["score"])

    def test_active_manager_state_is_never_overwritten(self):
        state = self.state()
        run_batch.atomic(run_batch.STATE, state)
        original = run_batch.STATE.read_bytes()
        risk_gate.persist_exclusion("029", "provider_blocked", "synthetic_hold", "packy")
        with run_batch.LOCK.open("a+") as handle:
            run_batch.fcntl.flock(handle.fileno(), run_batch.fcntl.LOCK_EX)
            with mock.patch.object(run_batch, "write_state", side_effect=AssertionError("manager state overwritten")), \
                    mock.patch.object(run_batch, "package_case", side_effect=AssertionError("concurrent delivery")):
                record = supervisor.cycle(1, False, ("029",))
        self.assertTrue(record["manager_alive"])
        self.assertEqual(run_batch.STATE.read_bytes(), original)
        self.assertEqual(record["case_conclusions"]["029"]["status"], "provider_blocked")

    def test_missing_state_initializes_conclusions_and_delivers_without_dispatch(self):
        risk_gate.persist_exclusion("029", "provider_blocked", "synthetic_hold", "packy")
        with mock.patch.object(run_batch, "initial_state", return_value=self.state()) as initial, \
                mock.patch.object(run_batch, "background", side_effect=AssertionError("risk recovery")):
            supervisor.cycle(1, True, ("029",))
            supervisor.cycle(2, True, ("029",))
        initial.assert_called_once()
        self.assertEqual(run_batch.read_state()["manager_status"], "terminal")
        self.assertFalse(run_batch.read_state()["formal_evaluation_completed"])
        self.assertEqual(run_batch.package_case.call_count, 1)

    def test_completed_missing_zip_is_repaired_without_new_court(self):
        state = self.state()
        row = state["cases"]["029"]
        row.update(status="completed", zip_verified=True, active_processes=0)
        for task in row["tasks"].values():
            task["status"] = "completed"
        with mock.patch.object(run_batch, "delivery_valid", return_value=False), \
                mock.patch("scoring.formal.build_four_scores") as matrix, \
                mock.patch.object(run_batch, "run_task", side_effect=AssertionError("completed court rerun")):
            run_batch.finalize_case(state, "029", False)
        matrix.assert_called_once()
        self.assertEqual(run_batch.package_case.call_count, 1)

    def test_new_worker_failure_generates_diagnostic_each_cycle_and_preserves_other_case(self):
        state = self.state()
        state["selected_cases"] = ["029", "031"]
        for ident in ("029", "031"):
            for name in run_batch.RUNS:
                state["cases"][ident]["tasks"][name]["status"] = "completed"
        path = run_batch.worker_paths("029", "gpt_r1", False)[0]
        run_batch.atomic(path, {"freeze_version": "audit-freeze", "status": "environment_failure",
                               "reason": "synthetic_error", "failure_phase": "court"})
        with mock.patch.object(run_batch, "finalize_case"):
            run_batch.inspect_case(state, "029", False)
            run_batch.inspect_case(state, "029", False)
            run_batch.inspect_case(state, "031", False)
        records = [json.loads(path.read_text()) for path in (self.root / "runtime_state" / "diagnostics" / "029").glob("*.json")]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["observations"], 2)
        self.assertEqual(records[0]["phase"], "court")
        self.assertEqual(state["cases"]["031"]["status"], "completed")

    def test_invalid_grading_receipt_is_local_grading_failure(self):
        state = self.state()
        run = run_batch.run_path("029", "gpt_r1", False)
        run_batch.atomic(run / "formal_scores" / "summary.json", {"status": "completed", "graders": {"gpt": {"status": "completed"}}})
        run_batch.inspect_case(state, "029", False)
        self.assertEqual(state["cases"]["029"]["status"], "grading_failure")
        self.assertTrue(state["cases"]["029"]["evidence_validation_failed"])
        records = [json.loads(path.read_text()) for path in (self.root / "runtime_state" / "diagnostics" / "029").glob("*.json")]
        self.assertEqual(records[0]["recoverability"], "no_automatic_retry")

    def test_local_message_mentioning_provider_blocked_is_not_safety_refusal(self):
        status, reason = run_batch.classify_failure(RuntimeError("failed to write provider_blocked metadata"))
        self.assertEqual(status, "environment_failure")

    def test_live_orphan_inflight_is_never_marked_unknown(self):
        state = self.state()
        state["cases"]["029"]["tasks"]["gpt_r1"]["status"] = "running"
        state["cases"]["029"]["tasks"]["seed_r1"]["status"] = "completed"
        run_batch.atomic(run_batch.STATE, state)
        run = run_batch.run_path("029", "gpt_r1", False)
        run_batch.atomic(run / "inflight_request.json", {"request_hash": "synthetic_inflight"})
        worker_path, worker_lock, log = run_batch.worker_paths("029", "gpt_r1", False)
        import os
        run_batch.atomic(worker_path, {"pid": os.getpid(), "status": "running", "freeze_version": "audit-freeze"})
        with worker_lock.open("a+") as handle:
            run_batch.fcntl.flock(handle.fileno(), run_batch.fcntl.LOCK_EX)
            with mock.patch.object(run_batch, "require_ready"):
                record = supervisor.cycle(1, False, ("029",))
        self.assertEqual(record["active_processes"], 1)
        self.assertFalse((run / "unknown_dispatch.json").exists())


if __name__ == "__main__":
    unittest.main()
