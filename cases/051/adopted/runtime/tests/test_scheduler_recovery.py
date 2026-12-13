"""Synthetic checks for isolated scheduling, ownership and safe recovery."""
import contextlib
import copy
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import risk_gate
import run_batch
import supervisor


class FinishedProcess:
    def poll(self):
        return 0


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="court-scheduler-test-")))
        self.stack.enter_context(mock.patch.object(run_batch, "ROOT", self.root))
        self.stack.enter_context(mock.patch.object(supervisor, "ROOT", self.root))
        for module, name, value in (
            (run_batch, "STATE", self.root / "runtime_state" / "batch.json"),
            (run_batch, "LOCK", self.root / "runtime_state" / "batch.lock"),
            (run_batch, "PROGRESS", self.root / "progress.json"),
            (supervisor, "LOCK", self.root / "runtime_state" / "supervisor.lock"),
            (supervisor, "HEARTBEAT", self.root / "runtime_state" / "supervisor_heartbeat.json"),
            (risk_gate, "STATE", self.root / "runtime_state"),
        ):
            self.stack.enter_context(mock.patch.object(module, name, value))
        self.stack.enter_context(mock.patch.object(run_batch, "verify", return_value={"version": "synthetic-freeze"}))
        self.stack.enter_context(mock.patch.object(supervisor, "verify", return_value={"version": "synthetic-freeze"}))
        self.stack.enter_context(mock.patch.object(run_batch, "POLL_SECONDS", 0))
        self.stack.enter_context(mock.patch.object(run_batch, "build_aggregate"))
        self.stack.enter_context(mock.patch.object(run_batch, "package_case", return_value={"zip_verified": True}))
        self.stack.enter_context(mock.patch.object(run_batch, "require_ready"))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        for name in ("socket.socket.connect", "socket.create_connection", "urllib.request.urlopen"):
            self.stack.enter_context(mock.patch(name, side_effect=AssertionError("External requests prohibited")))
        self.launched = []
        self.states = []

    def state(self, selected=("050", "051")):
        result = {"freeze_version": "synthetic-freeze", "mock": True, "selected_cases": list(selected),
                  "manager_status": "running", "cases": {}}
        for case_id in run_batch.CASE_IDS:
            status = "waiting" if case_id in selected else "skipped_risk"
            result["cases"][case_id] = {"status": status, "zip_verified": False,
                "tasks": {name: {"status": status} for name in run_batch.RUNS}}
        return result

    def install(self, state):
        run_batch.atomic(run_batch.STATE, state)

    def finish_worker(self, case_id, run_name, mock_mode):
        self.launched.append((case_id, run_name))
        path, worker_lock, log = run_batch.worker_paths(case_id, run_name, mock_mode)
        run_batch.atomic(path, {"freeze_version": "synthetic-freeze", "status": "completed"})
        return FinishedProcess()

    def test_agent_failure_and_unknown_dispatch_are_never_reclaimed(self):
        state = self.state()
        state["cases"]["050"]["tasks"]["gpt_r1"]["status"] = "agent_failure"
        unknown = run_batch.run_path("051", "gpt_r1", True) / "formal_scores" / "gpt" / "unknown_dispatch.json"
        run_batch.atomic(unknown, {"reason": "synthetic"})
        self.install(state)
        with mock.patch.object(run_batch, "start_worker", side_effect=self.finish_worker):
            run_batch.run_foreground(True, ("050", "051"), 2, True)
            run_batch.run_foreground(True, ("050", "051"), 2, True)
        self.assertEqual(self.launched, [("050", "seed_r1"), ("051", "seed_r1")])
        self.assertEqual(run_batch.read_state()["cases"]["050"]["status"], "agent_failure")
        self.assertEqual(run_batch.read_state()["cases"]["051"]["tasks"]["gpt_r1"]["reason"], "unknown_dispatch_requires_reconciliation")
        self.assertEqual(run_batch.read_state()["cases"]["051"]["status"], "reconciliation_required")
        self.assertEqual(run_batch.read_state()["manager_status"], "completed")

    def test_capacity_queues_tasks_and_starts_different_cases_first(self):
        self.install(self.state())
        original_write = run_batch.write_state
        def capture(state):
            self.states.append(copy.deepcopy(state))
            original_write(state)
        with mock.patch.object(run_batch, "write_state", side_effect=capture), \
                mock.patch.object(run_batch, "start_worker", side_effect=self.finish_worker):
            run_batch.run_foreground(True, ("050", "051"), 2, True)
        self.assertEqual(self.launched[:2], [("050", "gpt_r1"), ("051", "seed_r1")])
        first = self.states[0]
        self.assertEqual(first["cases"]["050"]["tasks"]["seed_r1"]["status"], "queued")
        self.assertEqual(first["active_processes"], 0)
        self.assertTrue(all(row["status"] == "completed" for ident, row in run_batch.read_state()["cases"].items() if ident in {"050", "051"}))

    def test_shipped_screening_schedules_only_public_offline_sessions(self):
        release = Path(__file__).resolve().parents[1]
        for name in ("screening/manifest.json", "config.json"):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((release / name).read_bytes())
        with mock.patch.object(run_batch, "start_worker", side_effect=self.finish_worker):
            run_batch.run_foreground(True, run_batch.CASE_IDS, 4, False)
        state = run_batch.read_state()
        self.assertEqual(state["cases"]["043"]["status"], "skipped_risk")
        self.assertTrue(state["cases"]["043"]["reason"])
        self.assertEqual(set(self.launched),
                         {(case, name) for case in run_batch.CASE_IDS if case != "043" for name in run_batch.RUNS})
        self.assertEqual(state["manager_status"], "completed")

    def test_single_case_program_error_does_not_block_other_case(self):
        self.install(self.state())
        def failing_worker(case_id, run_name, mock_mode):
            result = self.finish_worker(case_id, run_name, mock_mode)
            if case_id == "050":
                path = run_batch.worker_paths(case_id, run_name, mock_mode)[0]
                run_batch.atomic(path, {"freeze_version": "synthetic-freeze", "status": "environment_failure", "reason": "synthetic_program_error"})
            return result
        with mock.patch.object(run_batch, "start_worker", side_effect=failing_worker):
            run_batch.run_foreground(True, ("050", "051"), 2, True)
        self.assertEqual(run_batch.read_state()["cases"]["051"]["status"], "completed")
        self.assertEqual(run_batch.read_state()["cases"]["050"]["status"], "environment_failure")
        self.assertEqual(run_batch.read_state()["manager_status"], "completed")
        self.assertEqual(len(self.launched), 4)

    def test_mixed_outcomes_are_order_independent(self):
        for status in ("environment_failure", "grading_failure", "reconciliation_required", "blocked_history"):
            for failed in run_batch.RUNS:
                with self.subTest(status=status, failed=failed):
                    state = self.state(("050",))
                    row = state["cases"]["050"]
                    for name, task in row["tasks"].items():
                        task.update(status=status if name == failed else "completed", reason="synthetic_failure" if name == failed else None)
                    run_batch.refresh_case(state, "050", True)
                    self.assertEqual((row["status"], row["reason"]), (status, "synthetic_failure"))
                    run_batch.finalize_case(state, "050", True)
                    outcome = run_batch.package_case.call_args.kwargs["outcome"]
                    self.assertEqual(outcome["status"], status)
                    self.assertIsNone(outcome["score"])

    def test_worker_spawn_and_malformed_progress_are_isolated(self):
        self.install(self.state(("050", "051", "052")))
        progress = run_batch.run_path("050", "gpt_r1", True) / "progress.json"
        progress.parent.mkdir(parents=True)
        progress.write_text("{", encoding="utf-8")
        def start(case_id, run_name, mock_mode):
            if case_id == "051":
                raise OSError("synthetic launch failure")
            return self.finish_worker(case_id, run_name, mock_mode)
        with mock.patch.object(run_batch, "start_worker", side_effect=start):
            run_batch.run_foreground(True, ("050", "051", "052"), 4, True)
        state = run_batch.read_state()
        self.assertEqual(state["manager_status"], "completed")
        self.assertEqual(state["cases"]["050"]["reason"], "case_state_unreadable")
        self.assertEqual(state["cases"]["051"]["reason"], "worker_start_failed")
        self.assertEqual(state["cases"]["052"]["status"], "completed")

    def test_delivery_failure_persists_without_redispatch_and_sibling_delivers(self):
        self.install(self.state())
        def package(case_id, mock_mode, *, outcome):
            if case_id == "050":
                raise OSError("synthetic packaging failure")
            return {"zip_verified": True}
        with mock.patch.object(run_batch, "package_case", side_effect=package), \
                mock.patch.object(run_batch, "start_worker", side_effect=self.finish_worker):
            run_batch.run_foreground(True, ("050", "051"), 2, True)
            run_batch.run_foreground(True, ("050", "051"), 2, True)
        state = run_batch.read_state()
        run_batch.refresh_case(state, "050", True)
        failed = state["cases"]["050"]
        self.assertEqual(failed["evaluation_outcome"]["status"], "completed")
        self.assertEqual(failed["status"], "delivery_failure")
        self.assertFalse(failed["zip_verified"])
        self.assertTrue(state["cases"]["051"]["zip_verified"])
        self.assertEqual(state["manager_status"], "completed")
        self.assertEqual(len(self.launched), 4)

    def test_active_orphan_worker_is_observed_without_duplicate_start(self):
        self.install(self.state(("050",)))
        state = run_batch.read_state()
        state["cases"]["050"]["tasks"]["seed_r1"]["status"] = "completed"
        self.install(state)
        path, worker_lock, log = run_batch.worker_paths("050", "gpt_r1", True)
        run_batch.atomic(path, {"freeze_version": "synthetic-freeze", "status": "running", "pid": os.getpid()})
        worker_lock.parent.mkdir(parents=True, exist_ok=True)
        handle = worker_lock.open("a+")
        run_batch.fcntl.flock(handle.fileno(), run_batch.fcntl.LOCK_EX)
        def complete(delay):
            run_batch.atomic(path, {"freeze_version": "synthetic-freeze", "status": "completed"})
            run_batch.fcntl.flock(handle.fileno(), run_batch.fcntl.LOCK_UN)
            handle.close()
        with mock.patch.object(run_batch.time, "sleep", side_effect=complete), \
                mock.patch.object(run_batch, "start_worker", side_effect=AssertionError("Duplicate orphan worker")):
            run_batch.run_foreground(True, ("050",), 2, True)
        self.assertEqual(run_batch.read_state()["cases"]["050"]["status"], "completed")

    def test_stale_running_worker_recovers_safely_after_backoff(self):
        state = self.state(("050",))
        state["cases"]["050"]["tasks"]["gpt_r1"]["status"] = "running"
        state["cases"]["050"]["tasks"]["seed_r1"]["status"] = "completed"
        self.install(state)
        with mock.patch.object(run_batch, "start_worker", side_effect=self.finish_worker):
            run_batch.run_foreground(True, ("050",), 2, True)
            waiting = run_batch.read_state()
            self.assertEqual(waiting["cases"]["050"]["tasks"]["gpt_r1"]["status"], "retry_wait")
            waiting["cases"]["050"]["tasks"]["gpt_r1"]["next_retry_epoch"] = 0
            self.install(waiting)
            run_batch.run_foreground(True, ("050",), 2, True)
        self.assertEqual(self.launched, [("050", "gpt_r1")])

    def test_risk_and_unknown_cases_never_enter_supervisor_recovery(self):
        state = self.state()
        for row in state["cases"].values():
            for task in row["tasks"].values():
                task["status"] = "running"
        self.install(state)
        risk_gate.persist_exclusion("050", "provider_blocked", "synthetic refusal")
        for name in run_batch.RUNS:
            run_batch.atomic(run_batch.run_path("051", name, True) / "unknown_dispatch.json", {})
        def finalize(mock_mode, selected, capacity, resume, selected_runs):
            run_batch.run_foreground(mock_mode, selected, capacity, resume, selected_runs)
            return {"pid": 123}
        with mock.patch.object(run_batch, "background", side_effect=finalize), \
                mock.patch.object(run_batch, "start_worker", side_effect=AssertionError("Forbidden dispatch")) as start:
            first = supervisor.cycle(1, True)
            second = supervisor.cycle(2, True)
        start.assert_not_called()
        self.assertEqual(first["recoverable_cases"], [])
        self.assertEqual(first["needs_finalization"], ["050", "051"])
        self.assertEqual(second["action"], "none")
        self.assertEqual(run_batch.read_state()["cases"]["051"]["status"], "reconciliation_required")
        self.assertEqual(second["cycle"], 2)
        self.assertEqual(len((self.root / "runtime_state" / "supervisor_audit.jsonl").read_text().splitlines()), 2)

    def test_supervisor_resumes_running_state_and_is_singleton(self):
        self.install(self.state(("050",)))
        with mock.patch.object(run_batch, "background", return_value={"pid": 123}) as background:
            record = supervisor.cycle(1, True)
        self.assertEqual(record["action"], "manager_started")
        background.assert_called_once()
        supervisor.LOCK.parent.mkdir(parents=True, exist_ok=True)
        with supervisor.LOCK.open("a+") as handle:
            run_batch.fcntl.flock(handle.fileno(), run_batch.fcntl.LOCK_EX)
            self.assertTrue(supervisor.serve(60, 2, True)["already_running"])

    def test_worker_lock_prevents_duplicate_and_terminal_agent_failure_reuse(self):
        path, worker_lock, log = run_batch.worker_paths("050", "gpt_r1", True)
        worker_lock.parent.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(run_batch, "run_task", side_effect=AssertionError("Duplicate task")):
            with worker_lock.open("a+") as handle:
                run_batch.fcntl.flock(handle.fileno(), run_batch.fcntl.LOCK_EX)
                self.assertEqual(run_batch.worker_main("050", "gpt_r1", True), 0)
            run_batch.atomic(path, {"freeze_version": "synthetic-freeze", "status": "agent_failure"})
            self.assertEqual(run_batch.worker_main("050", "gpt_r1", True), 0)


if __name__ == "__main__":
    unittest.main()
