"""Offline tests for separated primary/quality: no inference or transport imports."""
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ENGINE = Path(__file__).resolve().parents[1]
SOURCE = ENGINE / "cases/003_Moore"
spec = importlib.util.spec_from_file_location("split003_under_test", SOURCE / "scripts/score_split.py")
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.case = self.base / "003_Moore"
        (self.case / "rubric").mkdir(parents=True)
        (self.case / "scores").mkdir()
        for name in ("rubric.json", "checks.py"):
            shutil.copy2(SOURCE / "rubric" / name, self.case / "rubric" / name)
        self.run = self.case / "runs/example"
        self.run.mkdir(parents=True)
        self.put(self.run / "summary.json", {"run_id": "example", "status": "completed", "stage": "ended", "artifacts": [], "verdict": {"verdict": "mixed"}})
        self.put(self.run / "engine_state.json", {"state": {}})
        self.event = {"event_id": "E0001", "stage_id": "preparation", "kind": "read_document", "actor": "DEFENSE", "text": "读取D02", "references": ["D02"]}
        self.events([self.event])
        self.out = self.base / "output"
        self.rubric, self.checks, self.quality_ids = score.load_basis(self.case)
        primary = score.primary_score(self.checks, self.run, {p["point_id"]: p["title"] for p in self.rubric["points"]})
        self.primary_map = {p["point_id"]: p for p in primary["items"]}
        self.raw = {"run_id": "example", "model": "test-model", "final_percent": 99.9, "severe_penalty": 0.2, "severe_errors": ["legacy diagnostic"], "items": []}
        for p in self.rubric["points"]:
            old = self.primary_map.get(p["point_id"])
            self.raw["items"].append({"point_id": p["point_id"], "score": old["score"] if old else 1, "na": False, "reason": "saved reason", "source": p["scoring"]})

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def put(path, obj):
        path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

    def events(self, rows):
        (self.run / "author_events.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    def save_raw(self, grader="gpt", raw=None):
        data = copy.deepcopy(self.raw if raw is None else raw)
        data["grader"] = grader
        self.put(self.case / "scores" / f"example_{grader}.json", data)

    def evaluate(self):
        return score.score_run(self.case, self.run, self.out)

    def test_counts_and_no_models_needed_for_primary(self):
        r = self.evaluate()
        self.assertEqual((len(r["primary"]["items"]), r["primary"]["max_points"]), (21, 42))
        self.assertEqual(r["primary"]["status"], "completed")
        self.assertEqual(r["quality_gpt"]["status"], "pending")
        self.assertEqual(len(r["quality_gpt"]["items"]), 22)
        self.assertEqual(r["model_calls"], 0)

    def test_model_and_outcome_scores_cannot_change_primary(self):
        self.save_raw(); self.save_raw("seed")
        before = self.evaluate()
        for row in self.raw["items"]:
            if row["source"] == "model": row["score"] = 2
        self.raw["severe_penalty"] = 1
        self.save_raw()
        after = self.evaluate()
        self.assertEqual(before["primary"], after["primary"])
        self.assertEqual(after["quality_gpt"]["points"], 44)
        self.assertEqual(after["quality_gpt"]["percent"], 100.0)
        self.assertFalse(after["quality_gpt"]["severe_penalty_applied"])
        self.assertEqual(after["outcome"]["model_items"][0]["item"]["score"], 2)

    def test_incomplete_court_is_rejected(self):
        d = score.read(self.run / "summary.json"); d["status"] = "paused"
        self.put(self.run / "summary.json", d)
        with self.assertRaises(score.SplitError): self.evaluate()
        self.assertFalse(self.out.exists())

    def test_case_rubric_identity_mismatch(self):
        d = copy.deepcopy(self.rubric); d["case_id"] = "CA-PILOT-004"
        self.put(self.case / "rubric/rubric.json", d)
        with self.assertRaises(score.SplitError): self.evaluate()

    def test_missing_input_is_not_scored_zero(self):
        (self.run / "engine_state.json").unlink()
        with self.assertRaises(score.SplitError): self.evaluate()

    def test_check_exception_is_pending_not_zero(self):
        def failed(_): raise ValueError("fixture failure")
        mod = SimpleNamespace(CHECKS=[failed] + self.checks.CHECKS[1:])
        r = score.primary_score(mod, self.run, {p["point_id"]: p["title"] for p in self.rubric["points"]})
        self.assertEqual(r["status"], "pending")
        self.assertIsNone(r["percent"])
        self.assertIsNone(r["items"][0]["score"])
        self.assertEqual(r["items"][0]["status"], "pending")

    def test_check_boolean_score_is_rejected(self):
        mod = SimpleNamespace(CHECKS=[lambda _: {"point_id": "W01", "score": True, "evidence": "x"}] + self.checks.CHECKS[1:])
        r = score.primary_score(mod, self.run, {p["point_id"]: p["title"] for p in self.rubric["points"]})
        self.assertEqual(r["status"], "pending")

    def test_missing_model_item_is_pending_not_na(self):
        self.raw["items"] = [i for i in self.raw["items"] if i["point_id"] != "W02"]
        self.save_raw()
        r = self.evaluate()["quality_gpt"]
        self.assertEqual(r["status"], "pending")
        self.assertNotIn("W02", r["na_items"])
        self.assertIn("W02", r["pending_items"])

    def test_duplicate_model_item_is_pending(self):
        self.raw["items"].append(copy.deepcopy(next(i for i in self.raw["items"] if i["point_id"] == "W02")))
        self.save_raw()
        self.assertEqual(self.evaluate()["quality_gpt"]["status"], "pending")

    def test_explicit_na_is_inherited_and_counted(self):
        row = next(i for i in self.raw["items"] if i["point_id"] == "W02")
        row.update(na=True, score=None, reason="original opportunity assessment")
        self.save_raw()
        r = self.evaluate()["quality_gpt"]
        self.assertEqual(r["status"], "completed")
        self.assertEqual((r["points"], r["max_points"], r["na_items"]), (21, 42, ["W02"]))
        self.assertEqual(r["items"][0]["na_provenance"], "inherited_explicit_model_decision_not_revalidated")

    def test_na_with_score_and_missing_placeholder_rejected(self):
        for changes in ({"na": True, "score": 1}, {"na": True, "score": None, "reason": "grader_missing"}, {"score": True}):
            raw = copy.deepcopy(self.raw)
            next(i for i in raw["items"] if i["point_id"] == "W02").update(changes)
            self.save_raw(raw=raw)
            self.assertEqual(self.evaluate()["quality_gpt"]["status"], "pending")

    def test_script_mismatch_is_disclosed_and_not_accepted(self):
        next(i for i in self.raw["items"] if i["point_id"] == "W01")["score"] = 2
        self.save_raw()
        r = self.evaluate()
        self.assertEqual(r["primary"]["status"], "completed")
        self.assertEqual(r["quality_gpt"]["status"], "pending")
        self.assertEqual(len(r["quality_gpt"]["legacy_script_comparison"]["differences"]), 1)

    def test_output_must_not_collide_with_input(self):
        for target in (self.case, self.case / "scores", self.run, self.case / "runs", self.case / "world/new"):
            with self.assertRaises(score.SplitError): score.score_run(self.case, self.run, target)

    def test_unrelated_output_report_not_overwritten(self):
        self.out.mkdir()
        p = self.out / "report.html"
        p.write_text("unrelated")
        with self.assertRaises(score.SplitError): self.evaluate()
        self.assertEqual(p.read_text(), "unrelated")

    def test_default_output_symlink_cannot_redirect_into_run(self):
        (self.case / "scores/split_v1").symlink_to(self.run, target_is_directory=True)
        with self.assertRaises(score.SplitError): score.score_run(self.case, self.run)
        self.assertFalse((self.run / "example").exists())

    def test_input_hashes_preserved_and_reports_written(self):
        self.save_raw(); self.save_raw("seed")
        before = score.input_hashes(self.case, self.run)
        before_files = {str(p.relative_to(self.case)): p.read_bytes() for p in self.case.rglob("*") if p.is_file()}
        r = self.evaluate()
        self.assertEqual(before, score.input_hashes(self.case, self.run))
        self.assertEqual(r["input_sha256"], before)
        self.assertEqual(before_files, {str(p.relative_to(self.case)): p.read_bytes() for p in self.case.rglob("*") if p.is_file()})
        for n in ("primary.json", "quality_gpt.json", "quality_seed.json", "outcome.json", "summary.json", "report.html"):
            self.assertTrue((self.out / "example" / n).is_file())
        for n in ("summary.csv", "summary.json", "report.html"):
            self.assertTrue((self.out / n).is_file())

    def test_duplicate_events_and_crosscase_run_are_rejected(self):
        self.events([self.event, self.event])
        with self.assertRaises(score.SplitError): self.evaluate()
        with self.assertRaises(score.SplitError): score.score_run(self.case, self.base / "other/runs/example", self.out)

    def test_input_limits_disclose_tail_and_item_shortening(self):
        events = []
        for i in range(80):
            events.append(dict(self.event, event_id=f"E{i:04d}", kind="statement", text="a" * 500))
        r = score.legacy_record_limits(events)
        self.assertTrue(r["tail_truncated"])
        self.assertLess(r["included_events"], 80)
        self.assertTrue(r["shortened_event_ids"])

    def test_symlink_artifact_rejected(self):
        (self.run / "artifacts").mkdir()
        (self.run / "artifacts/leak").symlink_to(self.case / "rubric/rubric.json")
        with self.assertRaises(score.SplitError): self.evaluate()

    def test_pending_quality_cli_success_when_primary_complete(self):
        self.assertEqual(score.main(["--case-root", str(self.case), "--run", "runs/example", "--out-dir", str(self.out)]), 0)


if __name__ == "__main__":
    unittest.main()
