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
import diagnostics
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
        self.stack.enter_context(mock.patch.object(diagnostics, "ROOT", self.root))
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

    def state(self, selected=("029", "031")):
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
        state["cases"]["029"]["tasks"]["gpt_r1"]["status"] = "agent_failure"
        unknown = run_batch.run_path("031", "gpt_r1", True) / "formal_scores" / "gpt" / "unknown_dispatch.json"
        run_batch.atomic(unknown, {"reason": "synthetic"})
        self.install(state)
        with mock.patch.object(run_batch, "start_worker", side_effect=self.finish_worker):
            run_batch.run_foreground(True, ("029", "031"), 2, True)
            run_batch.run_foreground(True, ("029", "031"), 2, True)
        self.assertEqual(self.launched, [("029", "seed_r1"), ("031", "seed_r1")])
        self.assertEqual(run_batch.read_state()["cases"]["029"]["status"], "agent_failure")
        self.assertEqual(run_batch.read_state()["cases"]["031"]["tasks"]["gpt_r1"]["reason"], "unknown_dispatch_requires_reconciliation")

    def test_capacity_queues_tasks_and_starts_different_cases_first(self):
        self.install(self.state())
        original_write = run_batch.write_state
        def capture(state):
            self.states.append(copy.deepcopy(state))
            original_write(state)
        with mock.patch.object(run_batch, "write_state", side_effect=capture), \
                mock.patch.object(run_batch, "start_worker", side_effect=self.finish_worker):
            run_batch.run_foreground(True, ("029", "031"), 2, True)
        self.assertEqual(self.launched[:2], [("029", "gpt_r1"), ("031", "gpt_r1")])
        first = self.states[0]
        self.assertEqual(first["cases"]["029"]["tasks"]["seed_r1"]["status"], "queued")
        self.assertEqual(first["active_processes"], 0)
        self.assertTrue(all(row["status"] == "completed" for ident, row in run_batch.read_state()["cases"].items() if ident in {"029", "031"}))

    def test_single_case_program_error_does_not_block_other_case(self):
        self.install(self.state())
        def failing_worker(case_id, run_name, mock_mode):
            result = self.finish_worker(case_id, run_name, mock_mode)
            if case_id == "029":
                path = run_batch.worker_paths(case_id, run_name, mock_mode)[0]
                run_batch.atomic(path, {"freeze_version": "synthetic-freeze", "status": "environment_failure", "reason": "synthetic_program_error"})
            return result
        with mock.patch.object(run_batch, "start_worker", side_effect=failing_worker):
            run_batch.run_foreground(True, ("029", "031"), 2, True)
        self.assertEqual(run_batch.read_state()["cases"]["031"]["status"], "completed")
        self.assertEqual(len(self.launched), 4)

    def test_active_orphan_worker_is_observed_without_duplicate_start(self):
        self.install(self.state(("029",)))
        state = run_batch.read_state()
        state["cases"]["029"]["tasks"]["seed_r1"]["status"] = "completed"
        self.install(state)
        path, worker_lock, log = run_batch.worker_paths("029", "gpt_r1", True)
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
            run_batch.run_foreground(True, ("029",), 2, True)
        self.assertEqual(run_batch.read_state()["cases"]["029"]["status"], "completed")

    def test_stale_running_worker_recovers_safely_after_backoff(self):
        state = self.state(("029",))
        state["cases"]["029"]["tasks"]["gpt_r1"]["status"] = "running"
        state["cases"]["029"]["tasks"]["seed_r1"]["status"] = "completed"
        self.install(state)
        with mock.patch.object(run_batch, "start_worker", side_effect=self.finish_worker):
            run_batch.run_foreground(True, ("029",), 2, True)
            waiting = run_batch.read_state()
            self.assertEqual(waiting["cases"]["029"]["tasks"]["gpt_r1"]["status"], "retry_wait")
            waiting["cases"]["029"]["tasks"]["gpt_r1"]["next_retry_epoch"] = 0
            self.install(waiting)
            run_batch.run_foreground(True, ("029",), 2, True)
        self.assertEqual(self.launched, [("029", "gpt_r1")])

    def test_risk_and_unknown_cases_never_enter_supervisor_recovery(self):
        state = self.state()
        for row in state["cases"].values():
            for task in row["tasks"].values():
                task["status"] = "running"
        self.install(state)
        risk_gate.persist_exclusion("029", "provider_blocked", "synthetic refusal")
        for name in run_batch.RUNS:
            run_batch.atomic(run_batch.run_path("031", name, True) / "unknown_dispatch.json", {})
        with mock.patch.object(run_batch, "background", side_effect=AssertionError("Forbidden recovery")):
            first = supervisor.cycle(1, True)
            second = supervisor.cycle(2, True)
        self.assertEqual(first["recoverable_cases"], [])
        self.assertEqual(second["cycle"], 2)
        self.assertEqual(len((self.root / "runtime_state" / "supervisor_audit.jsonl").read_text().splitlines()), 2)

    def test_supervisor_resumes_running_state_and_is_singleton(self):
        self.install(self.state(("029",)))
        with mock.patch.object(run_batch, "background", return_value={"pid": 123}) as background:
            record = supervisor.cycle(1, True)
        self.assertEqual(record["action"], "manager_started")
        background.assert_called_once()
        supervisor.LOCK.parent.mkdir(parents=True, exist_ok=True)
        with supervisor.LOCK.open("a+") as handle:
            run_batch.fcntl.flock(handle.fileno(), run_batch.fcntl.LOCK_EX)
            self.assertTrue(supervisor.serve(60, 2, True)["already_running"])

    def test_worker_lock_prevents_duplicate_and_terminal_agent_failure_reuse(self):
        path, worker_lock, log = run_batch.worker_paths("029", "gpt_r1", True)
        worker_lock.parent.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(run_batch, "run_task", side_effect=AssertionError("Duplicate task")):
            with worker_lock.open("a+") as handle:
                run_batch.fcntl.flock(handle.fileno(), run_batch.fcntl.LOCK_EX)
                self.assertEqual(run_batch.worker_main("029", "gpt_r1", True), 0)
            run_batch.atomic(path, {"freeze_version": "synthetic-freeze", "status": "agent_failure"})
            self.assertEqual(run_batch.worker_main("029", "gpt_r1", True), 0)

    def test_seed_history_hold_does_not_stop_independent_gpt(self):
        self.install(self.state(("029", "061")))
        def ready(case_id, mock_mode, version, run_name=None):
            if run_name == 'seed_r1':
                from launch_gate import LaunchBlocked
                raise LaunchBlocked('blocked_history', 'prior_seed_unknown')
        with mock.patch.object(run_batch, 'require_ready', side_effect=ready), \
                mock.patch.object(run_batch, 'start_worker', side_effect=self.finish_worker):
            run_batch.run_foreground(True, ('029', '061'), 2, True)
        self.assertEqual(self.launched, [('029', 'gpt_r1'), ('061', 'gpt_r1')])
        self.assertEqual(run_batch.read_state()['cases']['029']['tasks']['seed_r1']['status'], 'blocked_history')

    def test_ten_supervisor_cycles_preserve_waiting_original_request(self):
        self.install(self.state(('029',)))
        state = run_batch.read_state()
        state['cases']['029']['tasks']['seed_r1']['status'] = 'environment_failure'
        self.install(state)
        path, worker_lock, log = run_batch.worker_paths('029', 'gpt_r1', True)
        run_batch.atomic(path, {'freeze_version': 'synthetic-freeze', 'status': 'running',
                               'pid': os.getpid(), 'phase': 'court', 'heartbeat_epoch': 1})
        run = run_batch.run_path('029', 'gpt_r1', True)
        run_batch.atomic(run/'inflight_request.json', {'request_hash': 'synthetic-pending', 'started_at': 1})
        with worker_lock.open('a+') as handle:
            run_batch.fcntl.flock(handle.fileno(), run_batch.fcntl.LOCK_EX)
            with mock.patch.object(run_batch, 'start_worker', side_effect=AssertionError('Duplicate worker')), \
                    mock.patch.object(run_batch, 'background', return_value={'adoption_only': True}):
                for number in range(1, 11):
                    with mock.patch.object(supervisor.time, 'time', return_value=number*60):
                        record = supervisor.cycle(number, True)
                    self.assertEqual(record['active_processes'], 1)
                    self.assertFalse((run/'unknown_dispatch.json').exists())
                    self.assertTrue((run/'inflight_request.json').exists())


if __name__ == "__main__":
    unittest.main()
