import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
import runner


class RunnerTests(unittest.TestCase):
    def test_copy_filter(self):
        for name in ("world/facts.jsonl", "rubric/freezes/v1.json", "scores/summarize.py", "engine/run.py"):
            self.assertTrue(runner.included(name))
        for name in ("runs/gpt_r1/summary.json", "scores/summary.csv", "usage_ledger.jsonl", "engine/__pycache__/run.pyc", "../escape"):
            self.assertFalse(runner.included(name))

    def test_exact_native_calibration_modes(self):
        cmd = runner.court_command("003", "calibration_reference")
        self.assertIn("--mock", cmd)
        self.assertEqual(cmd[cmd.index("--jury") + 1], "llm")
        self.assertNotIn("--live", cmd)
        cmd = runner.court_command("004", "calibration_weak")
        self.assertIn("--live-env", cmd)
        self.assertEqual(cmd[cmd.index("--profile") + 1], "weak")

    def test_completion_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            p = root / "runs" / runner.run_id("calibration_reference") / "summary.json"
            runner.write(p, {"status": "completed", "stage": "ended", "mode": "mock_reference"})
            self.assertFalse(runner.court_complete("003", "calibration_reference", root))
            runner.write(p, {"status": "completed", "stage": "ended", "mode": "mock_reference+llm_jury"})
            self.assertTrue(runner.court_complete("003", "calibration_reference", root))
            runner.write(p, {"stage": "done", "mock": True, "journal_ok": True})
            self.assertFalse(runner.court_complete("004", "calibration_reference", root))
            runner.write(p, {"stage": "done", "mock": False, "journal_ok": True})
            self.assertTrue(runner.court_complete("004", "calibration_reference", root))

    def test_prepare_preserves_source_bytes_and_rejects_change(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with ZipFile(root / "source.zip", "w") as z:
                for case in runner.CASE_NAMES.values():
                    for name, content in (("engine/run.py", b"source\r\n"), ("rubric/rubric.json", b"{}"), ("scores/summarize.py", b"pass"), ("runs/old/summary.json", b"{}")):
                        z.writestr("top/" + case + "/" + name, content)
            runner.prepare(root)
            file = root / "cases/003_Moore/engine/run.py"
            self.assertEqual(file.read_bytes(), b"source\r\n")
            self.assertFalse((root / "cases/003_Moore/runs").exists())
            runner.verify(root)
            file.write_text("changed")
            with self.assertRaises(runner.LaunchError):
                runner.verify(root)

    def test_004_primary_precedes_optional_quality_and_pending_is_not_retried(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            name = "calibration_reference"
            score = root / "runs" / runner.run_id(name) / "scores/summary.json"
            state = {"jobs": {}}
            calls = []
            def invoke(case, job, command, args, current):
                calls.append(command)
                current["jobs"][job] = {"status": "completed"}
                self.assertEqual(case, "004")
                if "--grader" not in command:
                    runner.write(score, {"scripted_pct": 90.0})
                else:
                    self.assertEqual(runner.read(score)["scripted_pct"], 90.0)
                    runner.write(score, {"scripted_pct": 90.0, "model_graders": {"gpt-6-sol": {"P11": 2}}})
            with patch.object(runner, "invoke", side_effect=invoke):
                self.assertEqual(runner.grade_004(name, root, None, state), "pending")
                self.assertEqual(runner.grade_004(name, root, None, state), "pending")
            self.assertEqual(len(calls), 2)
            self.assertNotIn("--grader", calls[0])
            self.assertEqual(calls[1][-2:], ["--grader", "both"])
            self.assertEqual(runner.main_score("004", name, root), 90.0)

    def test_004_quality_transport_failure_retains_primary(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            name = "gpt_r1"
            score = root / "runs" / runner.run_id(name) / "scores/summary.json"
            runner.write(score, {"scripted_pct": 60.0})
            state = {"jobs": {}}
            with patch.object(runner, "invoke", side_effect=runner.LaunchError("transport failed")):
                with self.assertRaises(runner.LaunchError):
                    runner.grade_004(name, root, None, state)
            self.assertEqual(runner.main_score("004", name, root), 60.0)


if __name__ == "__main__":
    unittest.main()
