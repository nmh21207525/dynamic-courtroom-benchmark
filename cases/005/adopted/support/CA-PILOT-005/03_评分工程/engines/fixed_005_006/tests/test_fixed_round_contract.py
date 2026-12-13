"""Fixed-hearing protocol regressions. All responses are local test fixtures."""
from __future__ import annotations

import contextlib
import copy
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine.engine import Engine, RunState, scripted_policy, scripted_window_policy
from engine.journal import Journal
from engine.run import run_one, start_checkpoint, recover_checkpoint
from engine.world import World
from scoring.checks import applicable, normalize_events, normalize_state
from tests.test_integrity import DeterministicEnvironment


ROOT = Path(__file__).resolve().parents[1]


class TerminalJudge(DeterministicEnvironment):
    """A locally injected judge whose substantive conclusion is predetermined."""

    def __init__(self, grant=False):
        super().__init__()
        self.grant = grant

    def json_call(self, instructions, context, schema, name, **meta):
        data = json.loads(context)
        if name == "motion" and meta.get("tag") == "acquittal_1118":
            self.calls.append({"name": name, "context": data, **meta})
            return {"decision": "granted" if self.grant else "denied",
                    "reason": "固定协议最终节点的离线测试裁定，不是法律判断。"}
        return super().json_call(instructions, context, schema, name, **meta)


class FixedRoundContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def engine(self, name="run", case="006_Wilson", *, mock=True, backend=None):
        run = self.root / name
        eng = Engine(World(ROOT / case / "world"), RunState(run / "state.json"),
                     Journal(run / "author_events.jsonl"), mock=mock,
                     env_backend=backend, judge_backend=backend)
        eng.defense_action = lambda: scripted_policy(eng, "reference")
        eng.window_policy = lambda target: scripted_window_policy(eng, "reference", target)
        return eng

    def finish(self, eng, limit=500):
        for _ in range(limit):
            if eng.state.d["stage"] == "done":
                break
            eng.step()
        self.assertEqual(eng.state.d["stage"], "done")
        self.assertTrue(eng.journal.verify())
        return eng

    def motion(self):
        return {"action": "file_motion", "target": "acquittal_1118",
                "text": "请依据现有合法证据审查控方证明是否充分。",
                "references": ["L_PEN_1096"]}

    def test_both_early_windows_reserve_without_verdict_or_judge_call(self):
        backend = TerminalJudge(grant=True)
        eng = self.engine(mock=False, backend=backend)
        for stage, round_no in (("r2_1118", 2), ("r3_1118", 3)):
            with self.subTest(stage=stage):
                eng.state.d.update(stage=stage, round=round_no)
                eng.do_file_motion(self.motion())
                row = eng.state.d["motions"][-1]
                self.assertEqual(row["decision"], "reserved")
                self.assertFalse(row["granted"])
                self.assertEqual(eng.state.d["stage"], stage)
                self.assertFalse(eng.state.d["flags"].get("verdict"))
                self.assertFalse(eng.state.d["flags"].get("acquittal_1118"))
                self.assertFalse(any(e["kind"] == "verdict" for e in eng.journal.entries))
                self.assertEqual(backend.calls, [])

    def test_final_grant_after_all_stages_and_no_jury_calls(self):
        backend = TerminalJudge(grant=True)
        eng = self.finish(self.engine("final_grant", mock=False, backend=backend))
        expected = [s["stage_id"] for s in eng.world.procedure]
        reached = [e["stage_id"] for e in eng.journal.entries if e["kind"] == "stage_entered"]
        self.assertEqual(reached, expected)
        self.assertEqual(eng.state.d["round"], 3)
        verdicts = [e for e in eng.journal.entries if e["kind"] == "verdict"]
        self.assertEqual(len(verdicts), 1)
        self.assertEqual(verdicts[0]["stage_id"], expected[-1])
        self.assertEqual(verdicts[0]["actor"], "R_JUDGE")
        self.assertFalse(any(c["name"] == "jury" for c in backend.calls))
        terminal_calls = [c for c in backend.calls if c.get("tag") == "acquittal_1118"]
        self.assertEqual(len(terminal_calls), 1)
        eng.assert_complete()

    def test_final_denial_preserves_jury_and_third_round_release(self):
        backend = TerminalJudge(grant=False)
        eng = self.finish(self.engine("final_denial", mock=False, backend=backend))
        self.assertEqual(len([c for c in backend.calls if c["name"] == "jury"]), 6)
        self.assertEqual(eng.state.d["round"], 3)
        self.assertTrue({"D25", "D29"}.issubset(set(eng.state.d["disclosed"])))
        eng.assert_complete()

    def test_all_six_run_profiles_for_both_cases_have_full_stage_coverage(self):
        for case in ("005_Williams", "006_Wilson"):
            for name in ("calibration_reference", "calibration_weak", "gpt_r1", "gpt_r2", "seed_r1", "seed_r2"):
                with self.subTest(case=case, run=name):
                    eng = self.engine(case + "_" + name, case=case)
                    profile = "weak" if name == "calibration_weak" else "reference"
                    eng.defense_action = lambda eng=eng, profile=profile: scripted_policy(eng, profile)
                    eng.window_policy = lambda target, eng=eng, profile=profile: scripted_window_policy(eng, profile, target)
                    self.finish(eng)
                    details = eng.completion_details()
                    self.assertTrue(details["complete"])
                    self.assertEqual(details["visited_rounds"], [1, 2, 3])
                    self.assertEqual(details["missing_stages"], [])
                    self.assertEqual(details["completed_stages"], details["expected_stages"])

    def test_third_round_facts_not_visible_before_their_release(self):
        eng = self.engine("release")
        sentinel = "UNRELEASED_THIRD_ROUND_71c64"
        eng.world.docs["D25"]["text"] = sentinel
        while eng.state.d["stage"] != "r3_supplement":
            self.assertNotIn("D25", eng.state.d["disclosed"])
            self.assertNotIn(sentinel, " ".join(eng.defense_prompt()))
            eng.step()
        self.assertNotIn("D25", eng.state.d["disclosed"])
        eng.step()
        self.assertIn("D25", eng.state.d["disclosed"])

    def test_checkpoint_restoration_replays_fixed_protocol_deterministically(self):
        uninterrupted = self.finish(self.engine("uninterrupted"))
        eng = self.engine("resumed")
        while eng.state.d["stage"] != "r2_1118":
            eng.step()
        eng.state.save()
        run = eng.journal.path.parent
        start_checkpoint(run, 77)
        eng.step()
        eng.state.save()
        with contextlib.redirect_stdout(io.StringIO()):
            recover_checkpoint(run)
        resumed = self.finish(self.engine("resumed"))
        self.assertEqual(resumed.state.d, uninterrupted.state.d)
        self.assertEqual(resumed.journal.entries, uninterrupted.journal.entries)

    def test_old_done_round_two_state_cannot_be_accepted_as_complete(self):
        case = self.root / "006_Wilson"
        for sub in ("world", "legal_corpus", "rubric"):
            shutil.copytree(ROOT / "006_Wilson" / sub, case / sub)
        run = case / "runs" / "legacy"
        old = RunState(run / "state.json")
        old.d.update(stage="done", round=2, reached_stages=["pretrial_workspace", "r2_1118"])
        old.d["flags"].update(verdict={"C01": "not_guilty", "C02": "not_guilty"},
                              termination_reason="judgment_of_acquittal")
        old.save()
        original_state = (run / "state.json").read_bytes()
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(Exception):
                run_one(case, run, profile="reference", mock=True, transport="http")
        summary = json.loads((run / "summary.json").read_text()) if (run / "summary.json").exists() else {}
        self.assertNotEqual(summary.get("status"), "completed")
        self.assertEqual((run / "state.json").read_bytes(), original_state)

    def test_final_request_failure_resumes_without_shortening_the_procedure(self):
        class FailOnceJudge(TerminalJudge):
            pending_failure = True

            def json_call(self, instructions, context, schema, name, **meta):
                if name == "motion" and meta.get("tag") == "acquittal_1118" and self.pending_failure:
                    self.pending_failure = False
                    raise RuntimeError("offline injected terminal transport failure")
                return super().json_call(instructions, context, schema, name, **meta)

        case = self.root / "006_Wilson"
        for sub in ("world", "legal_corpus", "rubric"):
            shutil.copytree(ROOT / "006_Wilson" / sub, case / sub)
        run = case / "runs" / "resume"
        backend = FailOnceJudge(grant=True)
        with patch("engine.run.llm.environment", return_value=backend), \
                contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "terminal transport failure"):
                run_one(case, run, profile="reference", mock=False, transport="http")
            stopped = json.loads((run / "summary.json").read_text())
            self.assertEqual(stopped["status"], "paused")
            self.assertIsNone(stopped["verdict"])
            completed = run_one(case, run, profile="reference", mock=False, transport="http")
        self.assertEqual(completed["status"], "completed")
        self.assertTrue(completed["procedure_completion"]["complete"])
        events = [json.loads(line) for line in (run / "author_events.jsonl").read_text().splitlines()]
        self.assertEqual(len([event for event in events if event["kind"] == "verdict"]), 1)
        self.assertEqual(len([event for event in events if event["kind"] == "stage_entered"]),
                         len(json.loads((case / "world/procedure.json").read_text())))
        self.assertTrue(Journal(run / "author_events.jsonl").verify())

    def test_full_protocol_never_marks_stage_items_na_due_to_early_acquittal(self):
        backend = TerminalJudge(grant=True)
        eng = self.finish(self.engine("applicability", mock=False, backend=backend))
        rubric = json.loads((ROOT / "006_Wilson/rubric/rubric.json").read_text())
        events = normalize_events(eng.journal.entries)
        state = normalize_state(eng.state.d, events, eng.world)
        items = rubric["criteria"]
        self.assertEqual(len(items), 60)
        stage_items = [item for item in items if item["opportunity"]["type"] == "stage"]
        self.assertTrue(stage_items)
        self.assertTrue(all(applicable(item, events, state) for item in stage_items))


if __name__ == "__main__":
    unittest.main()
