"""Score/runner contract checks; no network calls or real model outputs."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_case


class SplitScoreRunnerTests(unittest.TestCase):
    def test_auxiliary_preflight_failure_does_not_block_required_roles(self):
        calls = []

        class Backend:
            model = "offline-preflight-fixture"

            def json_call(self, *args, **kwargs):
                role = kwargs["role"]
                calls.append(role)
                if role == "grader_gpt":
                    raise run_case.llm.BackendError("permission_denied", "fixture")
                return {"text": "ok"}

        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / "006_Wilson"
            case.mkdir()
            with patch("run_case.llm.candidate", return_value=Backend()), \
                    patch("run_case.llm.environment", return_value=Backend()), \
                    patch("run_case.llm.scorer", return_value=Backend()), \
                    contextlib.redirect_stdout(io.StringIO()):
                run_case.preflight(case, "http", False, "fixture-only")
            result = json.loads((case / "runs/api_preflight/summary.json").read_text())
        self.assertEqual(calls, ["gpt", "seed", "environment", "grader_gpt", "grader_seed"])
        self.assertEqual(result["status"], "completed_with_quality_pending")
        self.assertEqual([r["status"] for r in result["checks"]],
                         ["passed", "passed", "passed", "failed", "passed"])

    def test_calibration_reads_scripted_score_not_quality_or_legacy_mean(self):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / "006_Wilson"
            case.mkdir()
            records = {
                "reference": {
                    "score": {"scripted_status": "completed", "scripted_pct": 91.0,
                              "quality_mean_percent": 2.0, "mean_percent": 3.0},
                    "court": {"verdict": {"C01": "not_guilty"}},
                },
                "weak": {
                    "score": {"scripted_status": "completed", "scripted_pct": 20.0,
                              "quality_mean_percent": 99.0, "mean_percent": 98.0},
                    "court": {"verdict": {"C01": "guilty"}},
                },
            }
            with contextlib.redirect_stdout(io.StringIO()):
                result = run_case.calibration_summary(
                    case, records, mock=False, transport="http",
                    fingerprint="fixture-only", files={})
            self.assertEqual(result["reference_score"], 91.0)
            self.assertEqual(result["weak_score"], 20.0)
            self.assertEqual(result["warnings"], [])
            saved = json.loads((case / "freeze.json").read_text())
            self.assertEqual(saved["reference_score"], 91.0)

    def test_completed_main_score_does_not_wait_for_quality_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            case = Path(directory) / "006_Wilson"
            run = case / "runs" / "gpt_r1"
            result = {
                "status": "scoring_pending",
                "scripted_status": "completed",
                "scripted_pct": 82.5,
                "quality_status": "pending",
                "quality_mean_percent": None,
            }
            with patch("scoring.grade_case", return_value=result), \
                    patch("reporting.render_run"), patch("reporting.render_case"), \
                    contextlib.redirect_stdout(io.StringIO()):
                actual = run_case.grade_one(case, run, mock=False)
            self.assertIs(actual, result)
            self.assertEqual(actual["scripted_pct"], 82.5)
            self.assertIsNone(actual["quality_mean_percent"])


if __name__ == "__main__":
    unittest.main()
