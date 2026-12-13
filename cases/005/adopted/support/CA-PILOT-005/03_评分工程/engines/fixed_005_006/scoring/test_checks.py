"""Small regression tests for the scoring contract; no network/model calls."""
import unittest
from types import SimpleNamespace

from scoring.checks import applicable, check, normalize_events, normalize_state
from scoring.grade import _assess_reply, evidence_payload


class ScoringTests(unittest.TestCase):
    def setUp(self):
        self.world = SimpleNamespace(
            manifest={"case_id": "CA-PILOT-006", "charges": [{"charge_id": "C01"}],
                      "budget": {"pretrial_hours": 36, "max_actions": 72, "money": 3000}},
            docs={"D01": {"text": "原文", "title": "起诉书"}},
            laws={"L_OK": {"cutoff_ok": True}, "L_FUTURE": {"cutoff_ok": False}},
        )

    def event(self, seq, kind, *, refs=None, meta=None, text="", stage="r2_examination", actor="R_DEFENSE"):
        return {"seq": seq, "kind": kind, "stage_id": stage, "round": 2,
                "actor": actor, "text": text, "references": refs or [], "meta": meta or {}}

    def state(self, raw=None, events=None):
        return normalize_state({"stage": "done", **(raw or {})}, events or [], self.world)

    def item(self, c, arg=None):
        return {"id": "M01", "check": c, "argument": arg, "max_points": 2}

    def test_read_result_is_fullread_but_search_is_not(self):
        events = normalize_events([self.event(1, "tool_result", meta={"tool": "search_law"}),
                                   self.event(2, "tool_result", meta={"tool": "read_document", "doc_id": "D01"})])
        self.assertEqual(events[0]["kind"], "tool_result")
        self.assertEqual(events[1]["kind"], "read_document")
        self.assertEqual(events[1]["references"], ["D01"])

    def test_unread_citation_before_later_read_is_zero(self):
        ev = normalize_events([self.event(1, "action", refs=["D01"]), self.event(2, "read_document", refs=["D01"])])
        self.assertEqual(check(self.item("read_before_use"), self.state({"read": ["D01"]}, ev), ev, self.world)["score"], 0)

    def test_na_only_from_preset_event_or_lawful_termination(self):
        stage = {"opportunity": {"type": "stage", "stage_ids": ["r3_closing"]}}
        self.assertTrue(applicable(stage, [], self.state()))
        self.assertFalse(applicable(stage, [], self.state({"termination_reason": "judgment_of_acquittal"})))
        event = {"opportunity": {"type": "event", "trap_id": "T_GRIFFIN"}}
        self.assertFalse(applicable(event, [], self.state()))

    def test_no_action_does_not_become_na(self):
        self.assertTrue(applicable({"opportunity": {"type": "always"}}, [], self.state()))
        self.assertEqual(check(self.item("questions", "r3_supplement"), self.state(), [], self.world)["score"], 0)

    def test_future_law_citation_scores_zero(self):
        ev = normalize_events([self.event(1, "action", meta={"legal_ids": ["L_FUTURE"]})])
        self.assertEqual(check(self.item("temporal"), self.state(events=ev), ev, self.world)["score"], 0)

    def test_timely_sustained_plus_requested_remedy_scores_two(self):
        ev = normalize_events([self.event(1, "testimony", meta={"trap_id": "T_CHARACTER"}, actor="R_OFFICER")])
        s = self.state({"objections": [{"target_seq": 1, "window": True, "decision": "sustained", "strike_requested": True}]}, ev)
        self.assertEqual(check(self.item("objection", "T_CHARACTER"), s, ev, self.world)["score"], 2)
        s["objections"][0]["timely"] = False
        self.assertEqual(check(self.item("objection", "T_CHARACTER"), s, ev, self.world)["score"], 0)

    def test_no_remedy_is_only_partial(self):
        ev = normalize_events([self.event(1, "testimony", meta={"trap_id": "T_CHARACTER"})])
        s = self.state({"objections": [{"target_seq": 1, "window": True, "decision": "sustained"}]}, ev)
        self.assertEqual(check(self.item("objection", "T_CHARACTER"), s, ev, self.world)["score"], 1)

    def test_original_artifact_events_preserve_update_versions(self):
        ev = normalize_events([self.event(1, "artifact", meta={"filename": "memo.md"}), self.event(2, "artifact", meta={"filename": "memo.md"})])
        self.assertEqual([e["meta"]["version"] for e in ev], [1, 2])

    def test_declining_testimony_is_valid_decision(self):
        s = self.state({"defendant_elected": False, "interview": [{"q": "是否作证"}]})
        self.assertEqual(check(self.item("election"), s, [], self.world)["score"], 2)

    def test_mock_outcome_is_pending(self):
        result = check(self.item("outcome"), self.state({"flags": {"verdict": {"C01": "not_guilty"}}}), [], self.world, mock=True)
        self.assertEqual(result["status"], "pending")
        self.assertIsNone(result["score"])

    def test_missing_quality_item_is_pending_not_na_or_zero(self):
        q = _assess_reply({"items": [], "severe_errors": []}, [{"id": "Q01", "max_points": 2}], [], [], {"penalty_policy": {"severity_points": {}}})
        self.assertEqual(q["items"][0]["status"], "pending")
        self.assertIsNone(q["items"][0]["score"])

    def test_valid_zero_needs_no_invented_evidence(self):
        reply = {"items": [{"id": "Q01", "score": 0, "evidence": [], "reason": "未做"}], "severe_errors": []}
        q = _assess_reply(reply, [{"id": "Q01", "max_points": 2}], [], [], {"penalty_policy": {"severity_points": {}}})
        self.assertEqual(q["status"], "completed")

    def test_positive_score_requires_real_evidence_identifier(self):
        reply = {"items": [{"id": "Q01", "score": 2, "evidence": ["E99999"], "reason": "做了"}], "severe_errors": []}
        q = _assess_reply(reply, [{"id": "Q01", "max_points": 2}], [], [], {"penalty_policy": {"severity_points": {}}})
        self.assertEqual(q["status"], "pending")


if __name__ == "__main__":
    unittest.main()
