from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import freeze
import install_cutover as cutover
import prepare_experiment as prepare


class PreflightTests(unittest.TestCase):
    def test_seven_exact_screened_content_sets_and_quarantine(self):
        files = freeze.files()
        screens = [json.loads((freeze.ROOT / name).read_text())["cases"] for name in
                   ("screening/manifest.json", "audit/offline-risk-screen.json", "audit/framework-screening-candidate.json")]
        for case in cutover.CASE_IDS:
            receipt = prepare.screening_decision(case, files, *(screen[case] for screen in screens))
            self.assertTrue(receipt["external_processing_approved"])
        with self.assertRaisesRegex(ValueError, "outside_authorized_scope"):
            prepare.screening_decision("043", files, *(screen["043"] for screen in screens))
        name = next(name for name in files if name.startswith("cases/051/"))
        files[name] = "a" * 64
        with self.assertRaisesRegex(ValueError, "screened_input_mismatch"):
            prepare.screening_decision("051", files, *(screen["051"] for screen in screens))

    def test_owned_case_activity_conflicts_are_isolated(self):
        with tempfile.TemporaryDirectory() as dirname:
            releases = Path(dirname).resolve()
            old, current = releases / ("e" * 64), releases / ("d" * 64)
            old.mkdir()
            current.mkdir()
            history = {"cases": {case: {"prior_gpt_request_unreconciled": case == "052"} for case in cutover.CASE_IDS}}
            evidence = {"cases": dict.fromkeys(cutover.CASE_IDS)}
            heartbeat = {"batch_id": "dec6_formal_once", "cases": [
                {"case": case, "action": "case_stopped" if case != "056" else "running"} for case in cutover.CASE_IDS]}
            (old / "cases/050/runs/gpt_r1").mkdir(parents=True)
            lock = old / "runtime_state/workers/formal/051-gpt_r1.lock"
            lock.parent.mkdir(parents=True)
            lock.touch()
            with ExitStack() as stack:
                cutover.acquire(stack, lock)
                with patch.object(cutover, "check_case", side_effect=lambda stack, case, *args, **kw: history["cases"][case]):
                    rows, conflicts = prepare.inspect_cases(current, history, evidence, evidence, 1, heartbeat)
            self.assertEqual(conflicts, {"050": "prior_fresh8_run_present", "051": "case_writer_lock_held",
                                         "056": "native_case_stop_unobserved"})
            self.assertTrue(rows["052"]["prior_gpt_request_unreconciled"])
            self.assertEqual(set(rows), {"052", "054", "057", "058"})

    def test_incremental_native_marker_and_ledger(self):
        with tempfile.TemporaryDirectory() as dirname:
            root = Path(dirname).resolve()
            project = root / "cases/050/project/CA-PILOT-050"
            run = project / "runs/gpt_r1"
            run.mkdir(parents=True)
            (root / "state/locks").mkdir(parents=True)
            (root / "state/cases").mkdir()
            for lock in ("mac-050.lock", "repair-050.lock", "case-050.lock"):
                (root / "state/locks" / lock).touch()
            (project / ".run.lock").touch()
            marker = project / "STOP_REQUESTED.json"
            marker.write_text(json.dumps({"case": "050", "source": "operator_case_stop",
                                         "batch_id": "dec6_formal_once", "purpose": "handoff_to_CourtDec6Fresh8"}))
            (root / "state/cases/050.json").write_text(json.dumps({"case": "050", "batch_id": "dec6_formal_once",
                "status": "blocked_external", "worker_finished": True, "inflight": False}))
            (run / "summary.json").write_text('{"status":"paused"}')
            ledger = run / "call_attempts.jsonl"
            ledger.touch()
            evidence = {"marker": str(marker.relative_to(root)), "marker_sha256": hashlib.sha256(marker.read_bytes()).hexdigest()}
            legacy = {"ledger_path": str(ledger.relative_to(root)), "ledger_sha256": hashlib.sha256(b"").hexdigest(),
                      "seed_run_directory_present": False, "same_logical_request_prior_timeout_lines": [1]}
            with patch.object(cutover, "OLD", root), ExitStack() as stack, patch.object(cutover, "pin", wraps=cutover.pin) as pinned:
                handoff = cutover.check_case(stack, "050", evidence, legacy, prior_verification_ns=ledger.stat().st_ctime_ns+1)
                self.assertTrue(handoff["prior_gpt_request_unreconciled"])
                self.assertEqual([call.args[0] for call in pinned.call_args_list], [marker])
            with patch.object(cutover, "OLD", root), ExitStack() as stack:
                ledger.write_text("new request\n")
                with self.assertRaisesRegex(ValueError, "source_evidence_changed"):
                    cutover.check_case(stack, "050", evidence, legacy, prior_verification_ns=1)
            with patch.object(cutover, "OLD", root), ExitStack() as stack:
                (run / "inflight_request.json").touch()
                with self.assertRaisesRegex(ValueError, "old_inflight_marker"):
                    cutover.check_case(stack, "050", evidence, legacy, prior_verification_ns=1)
