"""Senior-compatible outputs contain actual inputs, never hidden author data."""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from engine.engine import Engine, RunState
from engine.journal import Journal
from engine.output_exports import finalize_jury_record
from engine.world import World
from scoring.grade import SCORING_PROTOCOL, summarize_case

ROOT = Path(__file__).resolve().parents[1]


class JuryBackend:
    def __init__(self, fail=False):
        self.contexts = []
        self.fail = fail

    def json_call(self, instructions, context, schema, name, **metadata):
        self.contexts.append(json.loads(context))
        if self.fail:
            raise RuntimeError("offline injected failure")
        return {**{c["charge_id"]: "guilty" for c in self.contexts[-1]["charges"]},
                "reason": "offline test fixture"}


class OutputExportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.case = Path(self.tmp.name) / "006_Wilson"
        self.run = self.case / "runs" / "gpt_r1"
        self.run.mkdir(parents=True)

    def engine(self, mock=False):
        engine = Engine(World(ROOT / "006_Wilson/world"), RunState(self.run / "state.json"),
                        Journal(self.run / "author_events.jsonl"), mock=mock)
        # Export-only unit fixture: all stages preceding the final node have
        # completed. Full chronological execution is tested independently.
        expected = engine.world.execution_policy["ordered_stages"]
        engine.state.d["entered_stages"] = list(expected)
        engine.state.d["completed_stages"] = list(expected[:-1])
        return engine

    def test_jury_export_equals_actual_calls_and_excludes_private_or_rejected_text(self):
        e = self.engine()
        backend = JuryBackend()
        e.env = backend
        e.state.d.update(stage="r3_verdict", round=3)
        e.state.d["excluded_documents"] = ["D02"]
        e.state.d["limited_documents"] = {"D01": "限于已准许用途"}
        e.emit("private_note", "R_DEFENSE", "PRIVATE_DO_NOT_EXPORT", audience=["R_DEFENSE"])
        e.emit("evidence", "R_PROSECUTOR", "EXCLUDED_DO_NOT_EXPORT", ["D02"])
        e.emit("evidence", "R_PROSECUTOR", "STRICKEN_DO_NOT_EXPORT", ["D01"], stricken=True)
        e.emit("evidence", "R_PROSECUTOR", "ADMITTED_TEXT", ["D01"])
        e.emit("closing", "R_DEFENSE", "VALID_ARGUMENT", [])
        e.run_jury()
        e.state.d["stage"] = "done"
        finalize_jury_record(self.run, e.state.d)
        data = json.loads((self.run / "jury_record.json").read_text())
        self.assertEqual(data["status"], "complete")
        self.assertEqual([x["context"] for x in data["juror_inputs"]], backend.contexts)
        self.assertEqual(len(backend.contexts), 6)
        text = json.dumps(data)
        for forbidden in ("PRIVATE_DO_NOT_EXPORT", "EXCLUDED_DO_NOT_EXPORT", "STRICKEN_DO_NOT_EXPORT"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(data["admitted_evidence"], backend.contexts[0]["evidence"])
        self.assertEqual(data["instructions"], backend.contexts[0]["instructions"])
        self.assertEqual(data["votes"], e.state.d["flags"]["jury_votes"])
        self.assertEqual(data["verdict"], e.state.d["flags"]["verdict"])

    def test_failed_call_does_not_claim_input_was_accepted(self):
        e = self.engine()
        e.env = JuryBackend(fail=True)
        e.state.d.update(stage="r3_verdict", round=3)
        with self.assertRaisesRegex(RuntimeError, "injected failure"):
            e.juror_vote(0)
        finalize_jury_record(self.run, e.state.d)
        data = json.loads((self.run / "jury_record.json").read_text())
        self.assertEqual(data["status"], "no_accepted_juror_calls")
        self.assertEqual(data["juror_inputs"], [])
        self.assertIsNone(data["admitted_evidence"])

    def test_mock_and_early_judgment_do_not_invent_real_juror_inputs(self):
        e = self.engine(mock=True)
        e.state.d.update(stage="r3_verdict", round=3)
        e.run_jury()
        finalize_jury_record(self.run, e.state.d, mock=True)
        data = json.loads((self.run / "jury_record.json").read_text())
        self.assertEqual(data["status"], "offline_placeholder")
        self.assertEqual(data["juror_inputs"], [])
        state = {"stage": "done", "flags": {"termination_reason": "judgment_of_acquittal",
                                             "verdict": {"C01": "not_guilty"}}}
        (self.run / "jury_record.json").unlink()
        finalize_jury_record(self.run, state)
        data = json.loads((self.run / "jury_record.json").read_text())
        self.assertEqual(data["status"], "not_convened_judgment_of_acquittal")
        self.assertIsNone(data["admitted_evidence"])
        self.assertEqual(data["verdict"], state["flags"]["verdict"])

    def test_completed_old_run_without_inputs_is_marked_unavailable(self):
        state = {"stage": "done", "flags": {"verdict_done": True, "verdict": {"C01": "guilty"}}}
        finalize_jury_record(self.run, state)
        data = json.loads((self.run / "jury_record.json").read_text())
        self.assertEqual(data["status"], "input_export_unavailable")
        self.assertIsNone(data["instructions"])

    def test_compatible_summaries_keep_main_score_and_operational_columns(self):
        (self.run / "scores").mkdir()
        score = {"protocol": SCORING_PROTOCOL, "run": "gpt_r1", "status": "completed",
                 "execution_protocol": "fixed-three-round-v1", "execution_completion": {"complete": True},
                 "scripted_status": "completed", "scripted_score": 90, "scripted_possible": 120,
                 "scripted_pct": 75, "quality_status": "completed", "quality_gpt_percent": 100,
                 "quality_seed_percent": 80, "quality_mean_percent": 90}
        (self.run / "scores/summary.json").write_text(json.dumps(score))
        run_summary = {"candidate": "gpt", "verdict": {"C01": "guilty"}, "hours_used": 28.5, "rejected": 3}
        (self.run / "summary.json").write_text(json.dumps(run_summary))
        summarize_case(self.case)
        with (self.case / "scores/汇总.csv").open(encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            self.assertEqual(reader.fieldnames, ["run", "score", "possible", "pct", "verdict", "hours", "rejected"])
            row = next(reader)
        self.assertEqual(row["pct"], "75")
        self.assertEqual(row["hours"], "28.5")
        self.assertEqual(row["rejected"], "3")
        self.assertEqual(json.loads(row["verdict"]), {"C01": "guilty"})
        with (self.case / "scores/summary.csv").open(encoding="utf-8-sig") as f:
            extended = next(csv.DictReader(f))
        self.assertEqual(extended["quality_gpt_percent"], "100")
        self.assertEqual(extended["scripted_pct"], "75")
        self.assertTrue((self.case / "scores/汇总.md").is_file())


if __name__ == "__main__":
    unittest.main()
