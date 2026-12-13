"""Offline regressions for the standalone 006 auxiliary-grade repair.

No test invokes a live provider or edits the delivered project/case inputs.
"""
from __future__ import annotations

import copy
import importlib.util
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
BASE = PROJECT / "tools"
sys.path.insert(0, str(PROJECT))
sys.dont_write_bytecode = True
from scoring import grade
from scoring.checks import normalize_events


def load_repair():
    spec = importlib.util.spec_from_file_location("repair_006_quality", BASE / "repair_006_quality.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(value, ensure_ascii=False, indent=2))


class RepairFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.r = load_repair()

    def setUp(self):
        self.rubric = read(PROJECT / "006_Wilson/rubric/rubric.json")
        self.criteria = [copy.deepcopy(x) for x in self.rubric["criteria"] if x["method"] != "script"]
        self.events = normalize_events([
            {"seq": 1, "event_id": "E00001", "kind": "closing", "actor": "R_DEFENSE",
             "round": 3, "stage_id": "r3_closing", "text": "请求分别审查证据与构成要件。",
             "references": [], "meta": {}},
            {"seq": 2, "event_id": "E00002", "kind": "question", "actor": "R_DEFENSE",
             "round": 1, "stage_id": "r1_examination", "text": "哪些事实是亲身观察？",
             "references": [], "meta": {}},
        ])
        self.artifacts = ["artifacts/memo.md"]

    def raw(self, score=0):
        return {"items": [{"id": x["id"], "score": score,
                           "evidence": ["E00001"] if score else [],
                           "reason": "固定离线测试评语"} for x in self.criteria],
                "severe_errors": []}

    def q(self, reply):
        q = grade._assess_reply(reply, self.criteria, self.events, self.artifacts, self.rubric)
        q.update({"raw_response": copy.deepcopy(reply), "provider": "ark", "model": "doubao-seed-evolving",
                  "effort": "high", "scoring_protocol": grade.SCORING_PROTOCOL,
                  "input_sha256": "fixture-source-hash"})
        return q

    def plan(self, q):
        return self.r.build_plan(q, self.criteria, self.events, self.artifacts, self.rubric, grade)

    def merge(self, q, response, plan):
        return self.r.merge_reply(q, response, plan, self.criteria, self.events, self.artifacts, self.rubric, grade)


class PureRepairTests(RepairFixture):
    def response(self, qid="Q01", score=1, evidence=None):
        return {"items": {qid: {"score": score,
                                "evidence": ["E00002"] if evidence is None else evidence,
                                "reason": "按固定原始材料重新核对"}}}

    def broken_one(self):
        reply = self.raw()
        reply["items"][0].update(score=2, evidence=["E99999"])
        return self.q(reply)

    def test_plan_identifies_invalid_refs_without_fuzzy_mapping(self):
        q = self.broken_one()
        q["raw_response"]["items"][0]["evidence"] = ["E1", "E00001-E00002", "D01", "F01"]
        plan = self.plan(q)
        self.assertEqual(plan["repair_ids"], ["Q01"])
        self.assertIn("Q01", plan["invalid_references"])
        self.assertEqual(len(plan["fixed_items"]), len(self.criteria) - 1)
        self.assertEqual(q["status"], "pending")

    def test_schema_limits_item_names_and_local_assessor_limits_refs(self):
        schema = self.r.repair_schema(["Q01", "Q11"], ["E00001", "E00002", "artifacts/memo.md"])
        from engine.llm import _validate
        valid = {"items": {**self.response()["items"], **self.response("Q11", score=0, evidence=[])["items"]}}
        _validate(valid, schema)
        bad = copy.deepcopy(valid)
        bad["items"]["Q01"]["evidence"] = ["E99999"]
        _validate(bad, schema)  # provider schema has no duplicated evidence enum
        q = self.broken_one()
        repaired = self.merge(q, self.response(evidence=["E99999"]), self.plan(q))
        self.assertEqual(repaired["status"], "pending")
        missing = copy.deepcopy(valid)
        del missing["items"]["Q11"]
        with self.assertRaises(Exception):
            _validate(missing, schema)
        extra = copy.deepcopy(valid)
        extra["items"]["Q99"] = {"score": 0, "evidence": [], "reason": "extra"}
        with self.assertRaises(Exception):
            _validate(extra, schema)

    def test_successful_ref_repair_preserves_raw_and_valid_items(self):
        q = self.broken_one()
        original = copy.deepcopy(q)
        plan = self.plan(q)
        repaired = self.merge(q, self.response(), plan)
        self.assertEqual(repaired["status"], "completed")
        self.assertEqual(repaired["raw_response"], original["raw_response"])
        self.assertEqual(q, original, "merge must not mutate the caller's original record")
        before = {i["id"]: i for i in original["items"] if i["status"] == "scored"}
        after = {i["id"]: i for i in repaired["items"]}
        for qid, value in before.items():
            self.assertEqual(after[qid], value)
        self.assertEqual(after["Q01"]["score"], 1, "invalid positive grade may be reevaluated, not forced full credit")
        self.assertEqual(after["Q01"]["evidence"], ["E00002"])
        self.assertIn("repair_history", repaired)

    def test_zero_without_evidence_is_valid_when_behavior_absent(self):
        q = self.broken_one()
        repaired = self.merge(q, self.response(score=0, evidence=[]), self.plan(q))
        self.assertEqual(repaired["status"], "completed")
        self.assertEqual(repaired["items"][0]["score"], 0)

    def test_positive_without_evidence_stays_pending(self):
        q = self.broken_one()
        repaired = self.merge(q, self.response(score=2, evidence=[]), self.plan(q))
        self.assertNotEqual(repaired["status"], "completed")
        self.assertEqual(repaired["items"][0]["status"], "pending")

    def test_invalid_new_reference_does_not_get_accepted(self):
        q = self.broken_one()
        try:
            repaired = self.merge(q, self.response(evidence=["E00001suffix"]), self.plan(q))
        except (ValueError, RuntimeError):
            return
        self.assertNotEqual(repaired["status"], "completed")

    def test_missing_duplicate_and_extra_items_have_explicit_treatment(self):
        reply = self.raw()
        reply["items"] = [i for i in reply["items"] if i["id"] != "Q01"]
        duplicate = next(copy.deepcopy(i) for i in reply["items"] if i["id"] == "Q11")
        reply["items"].append(duplicate)
        reply["items"].append({"id": "Q99", "score": 2, "reason": "not registered", "evidence": ["E00001"]})
        q = self.q(reply)
        plan = self.plan(q)
        self.assertEqual(set(plan["repair_ids"]), {"Q01", "Q11"})
        self.assertIn("Q99", str(plan["discarded_unregistered"]))
        response = {"items": {**self.response()["items"], **self.response("Q11", score=0, evidence=[])["items"]}}
        repaired = self.merge(q, response, plan)
        self.assertEqual(repaired["status"], "completed")
        ids = [i["id"] for i in repaired["items"]]
        self.assertEqual(ids.count("Q11"), 1)
        self.assertNotIn("Q99", ids)
        self.assertEqual(repaired["raw_response"], reply)
        self.assertIn("Q99", str(repaired["repair_history"]))

    def test_unrelated_valid_item_cannot_be_changed_by_repair(self):
        q = self.broken_one()
        response = self.response()
        response["items"]["Q02"] = {"score": 2, "evidence": ["E00002"], "reason": "malicious unrelated change"}
        try:
            repaired = self.merge(q, response, self.plan(q))
        except (ValueError, RuntimeError):
            return
        self.assertEqual(next(i for i in repaired["items"] if i["id"] == "Q02"),
                         next(i for i in q["items"] if i["id"] == "Q02"))

    def test_partial_repair_freezes_newly_valid_rows(self):
        reply = self.raw()
        reply["items"][0].update(score=2, evidence=["E99999"])
        reply["items"][3].update(score=1, evidence=["E55555"])
        q = self.q(reply)
        response = {"items": {**self.response()["items"],
                              **self.response("Q04", score=1, evidence=[])["items"]}}
        repaired = self.merge(q, response, self.plan(q))
        self.assertEqual(repaired["status"], "pending")
        plan = self.plan(repaired)
        self.assertEqual(plan["repair_ids"], ["Q04"])
        fixed = next(i for i in plan["fixed_items"] if i["id"] == "Q01")
        self.assertEqual(fixed["score"], 1)
        self.assertEqual(fixed["evidence"], ["E00002"])

    def test_invalid_severe_error_is_not_silently_removed(self):
        reply = self.raw()
        reply["severe_errors"] = [{"category": "fabrication", "event_id": "E99999", "reason": "invalid evidence"}]
        q = self.q(reply)
        plan = self.plan(q)
        self.assertTrue(plan["blocked_issues"])
        repaired = self.merge(q, {"items": {}}, plan)
        self.assertEqual(repaired["status"], "pending")

    def test_complete_grade_needs_no_repair_items(self):
        q = self.q(self.raw())
        plan = self.plan(q)
        self.assertEqual(plan["repair_ids"], [])
        self.assertEqual(len(plan["fixed_items"]), len(self.criteria))


class IntegrationRepairTests(RepairFixture):
    def setUp(self):
        super().setUp()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.case = self.root / "006_Wilson"
        self.case.mkdir()
        for name in ("world", "legal_corpus", "rubric"):
            (self.case / name).symlink_to(PROJECT / "006_Wilson" / name, target_is_directory=True)
        write(self.case / "freeze.json", {"fixture": "immutable", "calibration_status": "warning"})
        self.run = self.make_run("seed_r1")

    def tearDown(self):
        self.temp.cleanup()

    def make_run(self, name):
        run = self.case / "runs" / name
        run.mkdir(parents=True)
        from engine.world import World, EXECUTION_PROTOCOL
        world = World(self.case / "world")
        ordered = world.execution_policy["ordered_stages"]
        write(run / "state.json", {"stage": "done", "case_id": "CA-PILOT-006", "money_used": 0,
              "execution_protocol": EXECUTION_PROTOCOL, "completed_stages": ordered,
              "flags": {"verdict_done": True, "verdict": {"C01": "guilty", "C02": "guilty"}}})
        write(run / "summary.json", {"status": "completed", "stage": "done", "mock": False, "candidate": "ark"})
        write(run / "run_config.json", {"candidate": "ark", "profile": None, "mock": False})
        fixture_events = copy.deepcopy(self.events)
        for index, stage in enumerate(ordered, 1000):
            fixture_events.append({"event_id": "E%05d" % index, "kind": "stage_entered",
                "actor": "fixture", "stage_id": stage, "round": world.stage_by_id[stage]["round"],
                "text": "offline fixture", "references": [], "meta": {}})
        fixture_events.append({"event_id": "E02000", "kind": "verdict", "actor": "fixture",
            "stage_id": world.execution_policy["final_stage"], "round": 3,
            "text": "offline fixture", "references": [], "meta": {}})
        (run / "author_events.jsonl").write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in fixture_events))
        (run / "artifacts").mkdir()
        (run / "artifacts/memo.md").write_text("固定律师笔记内容，评分修复不得改写。")

        class Stub:
            model = "offline-scoring-stub"
            def json_call(self, instructions, payload, schema, *args, **kwargs):
                data = json.loads(payload)
                return {"items": [{"id": x["id"], "score": 0, "reason": "原始有效评分", "evidence": []}
                                  for x in data["criteria"]], "severe_errors": []}

        with patch("engine.llm.scorer", lambda provider, ledger: Stub()):
            grade.grade_case(self.case, run)
        return run

    def context(self, run=None):
        return self.r.prepare_context(self.root, self.case, run or self.run, grade)

    def make_pending(self, ids=("Q01",), run=None):
        run = run or self.run
        path = run / "scores/grader_seed.json"
        old = read(path)
        raw = copy.deepcopy(old["raw_response"])
        for row in raw["items"]:
            if row["id"] in ids:
                row.update(score=2, evidence=["E99999"])
        ctx = self.context(run)
        result = grade._assess_reply(raw, ctx["criteria"], ctx["events"], ctx["artifact_paths"], ctx["rubric"])
        old.update(result)
        old["raw_response"] = raw
        write(path, old)
        summary = read(run / "scores/summary.json")
        summary["quality_status"] = "pending"
        summary["quality_seed_percent"] = None
        summary["quality_mean_percent"] = None
        summary["quality_agreement"] = None
        summary["quality_model_graders"]["seed"].update(status="pending", quality_points=None, quality_percent=None,
                                                       validation_issues=result["validation_issues"])
        write(run / "scores/summary.json", summary)
        return old

    def respond(self, calls, bad_first=False):
        def call(instructions, payload, schema, round_number):
            calls.append({"round": round_number, "ids": list(payload["repair_ids"]), "schema": copy.deepcopy(schema)})
            return {"items": {qid: {"score": 1, "evidence": [] if bad_first and round_number == 1 and qid == "Q01" else ["E00002"],
                                    "reason": "测试模型按固定底稿核对"} for qid in payload["repair_ids"]}}
        return call

    def immutable_snapshot(self, run=None):
        run = run or self.run
        names = ("author_events.jsonl", "state.json", "summary.json", "run_config.json",
                 "scores/scripted_items.json", "scores/scripted_items.csv", "scores/grader_gpt.json", "artifacts/memo.md")
        result = {str(run / name): (run / name).read_bytes() for name in names}
        result[str(self.case / "freeze.json")] = (self.case / "freeze.json").read_bytes()
        return result

    def assert_unchanged(self, snapshot):
        for p, data in snapshot.items():
            self.assertEqual(Path(p).read_bytes(), data, p)

    def test_repair_one_and_preserve_all_primary_and_valid_grader_bytes(self):
        old = self.make_pending()
        ctx = self.context()
        before = self.immutable_snapshot()
        before_main = {k: v for k, v in read(self.run / "scores/summary.json").items() if not k.startswith("quality_")}
        calls = []
        with patch("engine.llm.ResponsesBackend._request", side_effect=AssertionError("unexpected network")), \
             patch("engine.run.run_one", side_effect=AssertionError("must not rerun court")):
            result = self.r.repair_run(ctx, call_fn=self.respond(calls))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["ids"], ["Q01"])
        self.assert_unchanged(before)
        self.assertEqual(read(ctx["sidecar"] / "before/grader_seed.json"), old)
        after = read(self.run / "scores/summary.json")
        self.assertEqual({k: v for k, v in after.items() if not k.startswith("quality_")}, before_main)
        self.assertEqual(after["quality_status"], "completed")
        self.assertIsNotNone(after["quality_seed_percent"])
        self.assertEqual(read(self.run / "scores/grader_seed.json")["raw_response"], old["raw_response"])

    def test_complete_repair_is_idempotent_no_more_calls(self):
        self.make_pending()
        calls = []
        self.r.repair_run(self.context(), call_fn=self.respond(calls))
        saved = (self.run / "scores/grader_seed.json").read_bytes()
        result = self.r.repair_run(self.context(), call_fn=lambda *a: self.fail("complete grade recalled model"))
        self.assertIn(result["status"], ("already_completed", "completed"))
        self.assertEqual((self.run / "scores/grader_seed.json").read_bytes(), saved)
        self.assertEqual(len(calls), 1)

    def test_partial_progress_survives_resume_and_only_pending_item_retried(self):
        self.make_pending(("Q01", "Q04"))
        calls = []
        result = self.r.repair_run(self.context(), call_fn=self.respond(calls, bad_first=True), max_rounds=1)
        self.assertEqual(result["status"], "pending")
        q = read(self.run / "scores/grader_seed.json")
        fixed_q04 = copy.deepcopy(next(i for i in q["items"] if i["id"] == "Q04"))
        result = self.r.repair_run(self.context(), call_fn=self.respond(calls), max_rounds=3)
        self.assertEqual(result["status"], "completed")
        self.assertEqual([c["round"] for c in calls], [1, 2])
        self.assertEqual(calls[1]["ids"], ["Q01"])
        final = read(self.run / "scores/grader_seed.json")
        self.assertEqual(next(i for i in final["items"] if i["id"] == "Q04"), fixed_q04)

    def test_hash_mismatch_refuses_without_call_or_mutation(self):
        self.make_pending()
        before = self.immutable_snapshot()
        qpath = self.run / "scores/grader_seed.json"
        q = read(qpath)
        q["input_sha256"] = "wrong-source-hash"
        write(qpath, q)
        with patch("engine.llm.scorer", side_effect=AssertionError("must not call model")), self.assertRaises(RuntimeError):
            self.context()
        self.assert_unchanged(before)

    def test_unrelated_completed_run_is_not_modified(self):
        other = self.make_run("gpt_r1")
        before = self.immutable_snapshot(other)
        before[str(other / "scores/grader_seed.json")] = (other / "scores/grader_seed.json").read_bytes()
        before[str(other / "scores/summary.json")] = (other / "scores/summary.json").read_bytes()
        self.make_pending()
        self.r.repair_run(self.context(), call_fn=self.respond([]))
        self.assert_unchanged(before)

    def test_saved_round_recovers_without_new_model_call(self):
        self.make_pending()
        ctx = self.context()
        with patch.object(self.r, "update_outputs", side_effect=RuntimeError("injected crash before output commit")):
            result = self.r.repair_run(ctx, call_fn=self.respond([]))
        self.assertEqual(result["status"], "pending")
        self.assertTrue((ctx["sidecar"] / "round-01.json").is_file())
        result = self.r.repair_run(self.context(), call_fn=lambda *a: self.fail("saved accepted repair should replay locally"))
        self.assertEqual(result["status"], "completed")
        self.assertEqual(read(self.run / "scores/summary.json")["quality_status"], "completed")

    def test_completed_grader_with_stale_summary_can_be_refreshed_locally(self):
        self.make_pending()
        ctx = self.context()
        self.r.repair_run(ctx, call_fn=self.respond([]))
        summary = read(self.run / "scores/summary.json")
        summary["quality_status"] = "pending"
        summary["quality_seed_percent"] = None
        write(self.run / "scores/summary.json", summary)
        before = self.immutable_snapshot()
        self.r.repair_run(self.context(), call_fn=lambda *a: self.fail("must not call for accepted grade"))
        after = read(self.run / "scores/summary.json")
        self.assertEqual(after["quality_status"], "completed")
        self.assertIsNotNone(after["quality_seed_percent"])
        self.assert_unchanged(before)

    def cli_fixture(self):
        shutil.copy2(PROJECT / "run_case.py", self.root / "run_case.py")
        runs = {"seed_r1": self.run}
        for name in ("calibration_reference", "calibration_weak", "gpt_r1", "gpt_r2", "seed_r2"):
            runs[name] = self.make_run(name)
        for name in ("calibration_reference", "calibration_weak", "seed_r1", "seed_r2"):
            self.make_pending(run=runs[name])
        return runs

    def test_cli_audit_is_read_only_and_calls_no_provider(self):
        runs = self.cli_fixture()
        before = {str(p): p.read_bytes() for run in runs.values() for p in run.rglob("*") if p.is_file()}
        import run_case
        with patch.object(run_case, "ROOT", self.root), \
             patch("engine.llm.scorer", side_effect=AssertionError("audit must not call models")), \
             patch("engine.run.run_one", side_effect=AssertionError("must not call court")), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            result = self.r.main(["--project-root", str(self.root), "--case", "006"])
        self.assertEqual(result, 0)
        self.assertIn("4份Seed质量评分待处理", output.getvalue())
        self.assert_unchanged(before)
        self.assertFalse((self.case / "quality_repair_summary.json").exists())

    def test_cli_fresh_case_missing_scores_cannot_claim_completion(self):
        shutil.copy2(PROJECT / "run_case.py", self.root / "run_case.py")
        shutil.rmtree(self.case / "runs")
        import run_case
        with patch.object(run_case, "ROOT", self.root), \
             patch("engine.llm.scorer", side_effect=AssertionError("missing input must not call models")), \
             patch("run_case.run_one", side_effect=AssertionError("must not create court runs")), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            result = self.r.main(["--project-root", str(self.root), "--case", "006", "--run"])
        self.assertNotEqual(result, 0)
        self.assertNotIn("[完成] 待定Seed质量评分已通过", output.getvalue())
        summary = read(self.case / "quality_repair_summary.json")
        self.assertEqual(summary["court_calls"], 0)
        self.assertEqual(len(summary["results"]), 6)
        self.assertTrue(all(row["status"] == "pending" for row in summary["results"]))

    def test_cli_four_repairs_only_ark_and_all_reports_refreshed(self):
        runs = self.cli_fixture()
        before = {}
        for run in runs.values():
            before.update(self.immutable_snapshot(run))
        for name in ("gpt_r1", "gpt_r2"):
            before[str(runs[name] / "scores/grader_seed.json")] = (runs[name] / "scores/grader_seed.json").read_bytes()
        calls = []
        class Stub:
            model = "doubao-seed-evolving"
            def __init__(self, provider, ledger):
                self.provider = provider
                self.ledger = ledger
            def json_call(self, instructions, payload, schema, *args, **kwargs):
                data = json.loads(payload)
                calls.append((self.provider, self.ledger.run_id, self.ledger.context, list(data["repair_ids"])))
                return {"items": {qid: {"score": 1, "evidence": ["E00002"], "reason": "CLI离线假模型"}
                                  for qid in data["repair_ids"]}}
        import run_case
        with patch.object(run_case, "ROOT", self.root), \
             patch.dict(os.environ, {"ARK_API_KEY": "offline-test-not-a-live-key"}), \
             patch("engine.llm.scorer", lambda provider, ledger: Stub(provider, ledger)), \
             patch("engine.llm.ResponsesBackend._request", side_effect=AssertionError("no network allowed")), \
             patch("run_case.run_one", side_effect=AssertionError("must not call court")), \
             contextlib.redirect_stdout(io.StringIO()):
            result = self.r.main(["--project-root", str(self.root), "--case", "006", "--run"])
            second = self.r.main(["--project-root", str(self.root), "--case", "006", "--run"])
        self.assertEqual(result, 0)
        self.assertEqual(second, 0)
        self.assertEqual(len(calls), 4)
        self.assertTrue(all(c[0] == "ark" for c in calls))
        self.assertEqual({c[1] for c in calls}, {"calibration_reference", "calibration_weak", "seed_r1", "seed_r2"})
        self.assertTrue(all(c[2].startswith(self.r.PROTOCOL + "-") and c[2] != "score-ark" for c in calls))
        self.assert_unchanged(before)
        for run in runs.values():
            self.assertEqual(read(run / "scores/summary.json")["quality_status"], "completed")
        report = (self.case / "report.html").read_text()
        self.assertIn("seed_r2", report)
        self.assertIn("completed", report)
        self.assertTrue((self.case / "scores/summary.csv").is_file())
        summary = read(self.case / "quality_repair_summary.json")
        self.assertEqual(summary["court_calls"], 0)
        self.assertFalse(summary["primary_scores_changed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
