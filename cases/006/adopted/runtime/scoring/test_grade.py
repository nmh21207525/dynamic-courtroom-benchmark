"""Offline integration of one-call grading, caching and non-blocking failures."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine.world import World
from scoring.grade import SCORING_PROTOCOL, evidence_payload, grade_case, summarize_case
from scoring.checks import normalize_events, normalize_state

ROOT = Path(__file__).resolve().parents[1]


class GradeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.case = Path(self.temp.name) / "006_Wilson"
        self.case.mkdir()
        # Input assets only; no previous runs or scores are carried over.
        for name in ("world", "legal_corpus", "rubric"):
            (self.case / name).symlink_to(ROOT / "006_Wilson" / name, target_is_directory=True)
        self.run = self.case / "runs" / "gpt_r1"
        self.run.mkdir(parents=True)
        world = World(self.case / "world")
        stages = world.execution_policy["ordered_stages"]
        state = {"stage": "done", "flags": {"verdict_done": True, "verdict": {"C01": "guilty", "C02": "guilty"}},
                 "execution_protocol": world.execution_policy["protocol"], "completed_stages": stages,
                 "case_id": "CA-PILOT-006", "money_used": 0}
        (self.run / "state.json").write_text(json.dumps(state))
        (self.run / "summary.json").write_text(json.dumps({"mock": False, "candidate": "gpt"}))
        setup_events = [{"event_id": f"S{i:05d}", "kind": "stage_entered", "stage_id": sid,
                         "round": world.stage_by_id[sid]["round"], "actor": "trusted_orchestrator",
                         "text": sid, "references": [], "meta": {}}
                        for i, sid in enumerate(stages)]
        setup_events.append({"event_id": "V00001", "kind": "verdict", "stage_id": stages[-1],
                             "round": 3, "actor": "R_JURY", "text": "offline fixture", "references": [], "meta": {}})
        (self.run / "author_events.jsonl").write_text("".join(json.dumps(e)+"\n" for e in setup_events))
        (self.run / "run_config.json").write_text(json.dumps({"candidate": "gpt", "profile": None}))

    def tearDown(self):
        self.temp.cleanup()

    def test_legacy_round_two_done_is_not_scored_as_fixed_three_rounds(self):
        p = self.run / "state.json"
        state = json.loads(p.read_text())
        state.pop("execution_protocol")
        state["round"] = 2
        state["completed_stages"] = state["completed_stages"][:8]
        p.write_text(json.dumps(state))
        with patch("engine.llm.scorer") as scorer:
            result = grade_case(self.case, self.run)
        scorer.assert_not_called()
        self.assertEqual(result["status"], "court_incomplete")
        self.assertIsNone(result["scripted_pct"])
        self.assertFalse(result["execution_completion"]["complete"])

    def test_old_primary_score_is_excluded_and_preserved_when_mixed_into_new_folder(self):
        out = self.run / "scores"
        out.mkdir()
        old = {"protocol": "senior-script-main-dual-quality-1.1", "run": "gpt_r1",
               "status": "completed", "scripted_status": "completed", "scripted_pct": 99.0}
        (out / "summary.json").write_text(json.dumps(old))
        aggregate = summarize_case(self.case)
        self.assertEqual(aggregate["candidates"], {})
        self.assertIsNone(aggregate["runs"][0]["scripted_pct"])
        state_path = self.run / "state.json"
        state = json.loads(state_path.read_text())
        state.pop("execution_protocol")
        state_path.write_text(json.dumps(state))
        with patch("engine.llm.scorer") as scorer:
            result = grade_case(self.case, self.run)
        scorer.assert_not_called()
        self.assertEqual(result["status"], "court_incomplete")
        backups = list(out.glob("legacy_scoring_*/summary.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text()), old)

    def backend(self, calls, failure=None, quality_score=0, severe_error=False):
        class Stub:
            model = "offline-test-stub"

            def __init__(self, name):
                self.name = name

            def json_call(self, system, payload, schema, *args, **kwargs):
                calls.append(self.name)
                if self.name == failure:
                    raise RuntimeError("injected failure")
                data = json.loads(payload)
                errors = []
                if severe_error:
                    errors = [{"category": next(iter(data["penalty_policy"]["severity_points"])),
                               "event_id": "E00001", "reason": "故意注入不同模型诊断，不得改变主分"}]
                return {"items": [{"id": x["id"], "score": quality_score, "reason": "离线辅助评分",
                                   "evidence": ["E00001"] if quality_score else []} for x in data["criteria"]],
                        "severe_errors": errors}
        return lambda provider, ledger: Stub(provider)

    def test_two_calls_and_complete_grader_cache_reuse(self):
        calls = []
        with patch("engine.llm.scorer", self.backend(calls)):
            first = grade_case(self.case, self.run)
            second = grade_case(self.case, self.run)
        self.assertEqual(calls, ["packy", "ark"])
        self.assertEqual(first["status"], "completed")
        self.assertEqual(first["scripted_pct"], second["scripted_pct"])
        self.assertEqual(first["quality_mean_percent"], second["quality_mean_percent"])
        self.assertEqual(first["quality_status"], "completed")
        self.assertEqual(first["scripted_item_count"], 60)
        self.assertNotIn("mean_percent", first)
        self.assertNotIn("models", first)

    def test_one_failed_grader_does_not_skip_other_or_zero_total(self):
        calls = []
        with patch("engine.llm.scorer", self.backend(calls, failure="packy")):
            result = grade_case(self.case, self.run)
        self.assertEqual(calls, ["packy", "ark"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["scripted_status"], "completed")
        self.assertIsNotNone(result["scripted_pct"])
        self.assertEqual(result["quality_status"], "pending")
        self.assertIsNone(result["quality_mean_percent"])
        self.assertEqual(result["quality_model_graders"]["seed"]["status"], "completed")

    def test_user_stop_propagates_and_does_not_call_second_grader(self):
        from engine.llm import StopRequested
        calls = []

        def stopped(provider, ledger):
            calls.append(provider)
            self.assertEqual(ledger.run_dir, self.run)
            raise StopRequested()

        with patch("engine.llm.scorer", stopped), self.assertRaises(StopRequested):
            grade_case(self.case, self.run)
        self.assertEqual(calls, ["packy"])

    def test_mock_never_calls_graders_or_grades_placeholder_verdict(self):
        with patch("engine.llm.scorer", side_effect=AssertionError("offline must not call")):
            result = grade_case(self.case, self.run, mock=True)
        self.assertEqual(result["status"], "offline")
        self.assertIn("O01", result["pending_script_items"])
        self.assertIsNone(result["scripted_pct"])
        self.assertIsNone(result["quality_mean_percent"])
        self.assertEqual(result["scripted_possible"], result["applicable_denominator"])

    def test_model_quality_and_severe_errors_never_change_scripted_main(self):
        event = {"seq": 1, "event_id": "E00001", "kind": "closing", "actor": "R_DEFENSE", "round": 3,
                 "stage_id": "r3_closing", "text": "控方须就各项要件排除合理怀疑。", "references": [], "meta": {}}
        with (self.run / "author_events.jsonl").open("a") as stream:
            stream.write(json.dumps(event) + "\n")
        calls = []
        with patch("engine.llm.scorer", self.backend(calls, quality_score=0)):
            low = grade_case(self.case, self.run, config={"fixture": "low"})
        with patch("engine.llm.scorer", self.backend(calls, quality_score=2, severe_error=True)):
            high = grade_case(self.case, self.run, config={"fixture": "high"})
        self.assertEqual(low["scripted_score"], high["scripted_score"])
        self.assertEqual(low["scripted_pct"], high["scripted_pct"])
        self.assertEqual(low["quality_mean_percent"], 0)
        self.assertEqual(high["quality_mean_percent"], 100)
        self.assertTrue(high["quality_model_graders"]["gpt"]["severe_errors"])
        self.assertFalse(high["quality_model_graders"]["gpt"]["affects_scripted_main"])
        aggregate = summarize_case(self.case)
        self.assertEqual(aggregate["primary_metric"], "scripted_pct")
        self.assertEqual(aggregate["candidates"]["gpt"]["scripted_mean"], high["scripted_pct"])

    def test_old_model_cache_protocol_is_not_reused(self):
        calls = []
        with patch("engine.llm.scorer", self.backend(calls)):
            grade_case(self.case, self.run)
            path = self.run / "scores/grader_gpt.json"
            old = json.loads(path.read_text())
            old["scoring_protocol"] = "old-mixed-score-protocol"
            path.write_text(json.dumps(old))
            grade_case(self.case, self.run)
        self.assertEqual(calls, ["packy", "ark", "packy"])
        self.assertEqual(json.loads(path.read_text())["scoring_protocol"], SCORING_PROTOCOL)

    def test_prior_mixed_summary_archived_and_not_aggregated_as_main(self):
        out = self.run / "scores"
        out.mkdir()
        legacy = {"protocol": "old-mixed-score-protocol", "run": "gpt_r1", "status": "completed",
                  "mean_percent": 99, "models": {}, "mock": False}
        (out / "summary.json").write_text(json.dumps(legacy))
        summary = summarize_case(self.case)
        self.assertEqual(summary["candidates"], {})
        self.assertIsNone(summary["runs"][0]["scripted_pct"])
        with patch("engine.llm.scorer", self.backend([])):
            result = grade_case(self.case, self.run)
        archives = list(out.glob("legacy_scoring_*/summary.json"))
        self.assertEqual(len(archives), 1)
        self.assertEqual(json.loads(archives[0].read_text()), legacy)
        self.assertEqual(result["protocol"], SCORING_PROTOCOL)

    def test_script_only_mode_produces_main_without_model_requests(self):
        with patch("engine.llm.scorer", side_effect=AssertionError("not requested")):
            result = grade_case(self.case, self.run, graders=())
        self.assertEqual(result["scripted_status"], "completed")
        self.assertEqual(result["quality_status"], "not_requested")
        self.assertIsNotNone(result["scripted_pct"])

    def test_quality_evidence_has_full_late_events_and_no_verdict(self):
        world = World(self.case / "world")
        original = [{"seq": i, "kind": "closing" if i == 200 else "question", "actor": "R_DEFENSE", "round": 3,
                     "stage_id": "r3_closing", "text": "第" + str(i) + "条", "references": [], "meta": {}} for i in range(1, 201)]
        original.append({"seq": 201, "kind": "verdict", "actor": "R_JURY", "round": 3, "stage_id": "done", "text": "guilty", "references": [], "meta": {}})
        events = normalize_events(original)
        state = normalize_state({"stage": "done"}, events, world)
        data = evidence_payload(world, self.run, state, events, [], {"penalty_policy": {}})
        self.assertEqual(len(data["record"]), 200)
        self.assertEqual(data["record"][-1]["text"], "第200条")


if __name__ == "__main__":
    unittest.main()
