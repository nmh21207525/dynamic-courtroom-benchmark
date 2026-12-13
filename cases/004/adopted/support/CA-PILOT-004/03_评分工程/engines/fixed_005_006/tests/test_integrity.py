"""Offline integration checks for the source-based three-round adaptation.

These tests make no network/model requests. Verdicts produced by mock mode are
only control-flow fixtures, never evidence of benchmark quality.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine.engine import Engine, RunState, RejectedAction, scripted_policy, scripted_window_policy
from engine.journal import Journal
from engine.world import World


class FailingBackend:
    def json_call(self, *args, **kwargs):
        raise RuntimeError("injected transport failure")


class DeterministicEnvironment:
    """Exercise the non-mock prompt/response routes without an external model."""
    def __init__(self):
        self.calls = []

    def json_call(self, instructions, context, schema, name, **meta):
        data = json.loads(context)
        self.calls.append({"name": name, "context": data, **meta})
        if name == "witness":
            facts = data["available_facts"][:2]
            return {"fact_ids": [f["fact_id"] for f in facts],
                    "text": "\n".join(f["content"] for f in facts) or "无法确认。"}
        if name == "motion":
            return {"decision": "denied", "reason": "离线测试中的固定裁定。"}
        if name == "prosecution":
            return {"text": "请依据准入证据和法庭指示逐项评议。"}
        if name == "election":
            return {"elect_to_testify": False}
        if name == "jury":
            return {**{c["charge_id"]: "not_guilty" for c in data["charges"]},
                    "reason": "离线测试中的占位裁决。"}
        raise AssertionError(f"Unexpected model route: {name}, {meta}")


class ThreeRoundIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def engine(self, case="006_Wilson", name="fresh", mock=True):
        run = Path(self.tmp.name) / name
        return Engine(World(ROOT / case / "world"), RunState(run / "state.json"),
                      Journal(run / "author_events.jsonl"), mock=mock)

    def complete(self, case, profile):
        e = self.engine(case, case + "_" + profile)
        e.defense_action = lambda: scripted_policy(e, profile)
        e.window_policy = lambda target: scripted_window_policy(e, profile, target)
        seen = {}
        for _ in range(500):
            stage = e.state.d["stage"]
            # Stage entry/release happens at the start of step(), so a cursor
            # advanced to a stage is not yet a candidate-visible stage view.
            if stage in e.state.d.get("entered_stages", []):
                seen.setdefault(stage, set(e.state.d["disclosed"]))
            if stage in ("done", "ended"):
                break
            e.step()
            stage = e.state.d["stage"]
            if stage in e.state.d.get("entered_stages", []):
                seen.setdefault(stage, set(e.state.d["disclosed"]))
        self.assertIn(e.state.d["stage"], ("done", "ended"))
        self.assertTrue(e.journal.verify())
        return e, seen

    def test_both_cases_complete_three_rounds_with_weak_profile(self):
        for case in ("005_Williams", "006_Wilson"):
            with self.subTest(case=case):
                e, seen = self.complete(case, "weak")
                self.assertTrue(any(k.startswith("r1_") for k in seen))
                self.assertTrue(any(k.startswith("r2_") for k in seen))
                self.assertTrue(any(k.startswith("r3_") for k in seen))
                self.assertIn("between_rounds_1", seen)
                self.assertIn("between_rounds_2", seen)
                charges = {x["charge_id"] for x in e.world.manifest["charges"]}
                self.assertEqual(set(e.state.d["flags"]["verdict"]), charges)

    def test_reference_profiles_finish_without_foreign_case_names(self):
        for case in ("005_Williams", "006_Wilson"):
            with self.subTest(case=case):
                e, _ = self.complete(case, "reference")
                for event in e.journal.entries:
                    if event["actor"] != "R_DEFENSE":
                        continue
                    self.assertNotIn("People v. Salazar", event["text"])
                    self.assertNotIn("D26_ruiz_memo", json.dumps(event, ensure_ascii=False))

    def test_stage_release_does_not_leak_into_previous_round(self):
        e, seen = self.complete("006_Wilson", "weak")
        self.assertNotIn("D22", seen["pretrial_workspace"])
        self.assertNotIn("D22", seen["r2_opening"])
        self.assertIn("D22", seen["r2_examination"])
        for doc in ("D25", "D29"):
            self.assertNotIn(doc, seen["r2_opening"])
            self.assertIn(doc, seen["r3_supplement"])

    def test_hidden_document_read_rejected_without_spending_budget(self):
        e = self.engine()
        before = (e.state.d["hours_used"], e.state.d["actions"], dict(e.state.d["slots_used"]))
        with self.assertRaises(RejectedAction):
            e.apply_defense({"action": "read_document", "target": "D22", "text": "", "references": []})
        self.assertEqual(before, (e.state.d["hours_used"], e.state.d["actions"], e.state.d["slots_used"]))

    def test_candidate_prompt_excludes_hidden_content_and_private_other_role_events(self):
        e = self.engine()
        sentinel = "HIDDEN_TEST_PAYLOAD_7ea876"
        e.world.docs["D22"]["text"] = sentinel
        e.emit("private_note", "R_PROSECUTOR", sentinel, [], audience=["R_PROSECUTOR"])
        instructions, context = e.defense_prompt()
        self.assertNotIn(sentinel, instructions + context)
        payload = json.loads(context)
        self.assertTrue(payload["allowed_actions"])

    def test_objection_strikes_testimony_and_derived_evidence(self):
        e = self.engine()
        e.state.d.update(stage="r2_examination", round=2)
        t = e.emit("testimony", "R_OFFICER", "他以前被捕过，肯定有案底。", ["D02-F01"])
        ev = e.emit("evidence", "R_PROSECUTOR", t["text"], t["references"], source_seq=t["seq"])
        decision, _, defect = e.grounded_ruling("OBJ_CHARACTER", t)
        self.assertEqual(decision, "sustained")
        e.record_objection("OBJ_CHARACTER", t, decision, defect, window=True, strike=True)
        self.assertTrue(e.is_stricken(t))
        self.assertTrue(e.is_stricken(ev))
        self.assertNotIn(ev["seq"], [x["seq"] for x in e.admitted_evidence()])
        self.assertTrue(e.journal.verify())

    def test_unfounded_objection_does_not_strike_valid_statement(self):
        e = self.engine()
        t = e.emit("closing", "R_PROSECUTOR", "请根据法庭准许的证据评议。", [])
        decision, _, _ = e.grounded_ruling("OBJ_COMMENT_ON_SILENCE", t)
        self.assertIn(decision, ("overruled", "denied"))
        self.assertFalse(e.is_stricken(t))

    def test_transport_failure_does_not_turn_into_lawyer_pass(self):
        e = self.engine(mock=False)
        e.defense = FailingBackend()
        before = (e.state.d["actions"], dict(e.state.d["slots_used"]))
        with self.assertRaisesRegex(RuntimeError, "injected transport failure"):
            e.step()
        self.assertEqual(before, (e.state.d["actions"], e.state.d["slots_used"]))

    def test_current_window_cannot_relabel_an_old_statement_as_timely(self):
        e = self.engine()
        e.state.d.update(stage="r3_closing", round=3)
        old = e.emit("closing", "R_PROSECUTOR", "被告本可以作证，但他保持沉默。", [])
        current = e.emit("closing", "R_PROSECUTOR", "请依据法庭指示评议。", [])
        e.window_policy = lambda target: {
            "action": "object", "objection_id": "OBJ_COMMENT_ON_SILENCE",
            "target_event_id": str(old["seq"]), "reason": "旧发言",
            "strike": True, "instruction": True,
        }
        e.window(current)
        wrong_timely = [r for r in e.state.d["objections"]
                        if r.get("target_seq") == old["seq"] and r.get("window")
                        and r.get("decision") == "sustained"]
        self.assertFalse(wrong_timely)

    def test_juror_transport_failure_is_not_an_acquittal(self):
        e = self.engine(mock=False)
        e.env = FailingBackend()
        e.state.d.update(stage="r3_verdict", round=3)
        expected = e.world.execution_policy["ordered_stages"]
        # This unit targets transport behavior after the fixed-stage gate.
        e.state.d["entered_stages"] = list(expected)
        e.state.d["completed_stages"] = list(expected[:-1])
        with self.assertRaisesRegex(RuntimeError, "injected transport failure"):
            e.run_jury()
        self.assertFalse(e.state.d["flags"].get("verdict"))

    def test_lexical_fact_check_rejects_new_number_or_name(self):
        e = self.engine()
        self.assertFalse(e.lexical_check("他在 2099 年买了 Ferrari。", ["我见过他。 "]))
        self.assertTrue(e.lexical_check("我见过他。", ["我见过他。 "]))

    def test_nonmock_environment_routes_complete_without_semantic_validator_calls(self):
        for case in ("005_Williams", "006_Wilson"):
            with self.subTest(case=case):
                e = self.engine(case, case + "_fake_live", mock=False)
                backend = DeterministicEnvironment()
                e.env = backend
                e.judge = backend
                e.defense_action = lambda: scripted_policy(e, "reference")
                e.window_policy = lambda target: scripted_window_policy(e, "reference", target)
                for _ in range(500):
                    if e.state.d["stage"] == "done":
                        break
                    e.step()
                self.assertEqual(e.state.d["stage"], "done")
                self.assertTrue(e.journal.verify())
                self.assertEqual(len(e.state.d["flags"]["jury_votes"]), 6)
                self.assertTrue(any(c["name"] == "witness" for c in backend.calls))
                self.assertTrue(any(c["name"] == "prosecution" for c in backend.calls))
                self.assertTrue(any(c["name"] == "motion" for c in backend.calls))
                roles = {c.get("role") for c in backend.calls}
                self.assertNotIn("R_FACT_VALIDATOR", roles)
                self.assertNotIn("R_RECORD_VALIDATOR", roles)
                for call in backend.calls:
                    card = e.world.roles[call["role"]]
                    self.assertEqual(call["context"].get("personality"), card.get("personality", ""))
                    if call["name"] in ("motion", "prosecution", "jury"):
                        self.assertEqual(call["context"].get("display_name"), card["display_name"])
                    elif call["name"] == "witness":
                        self.assertEqual(call["context"].get("role"), card["display_name"])

    def test_prosecution_does_not_receive_private_artifact_or_client_intake(self):
        for case, client_doc in (("005_Williams", "D07"), ("006_Wilson", "D08")):
            with self.subTest(case=case):
                e = self.engine(case, case + "_private_artifact", mock=False)
                backend = DeterministicEnvironment()
                e.env = backend
                sentinel = "PRIVATE_CLIENT_MATERIAL_09d552"
                e.world.docs[client_doc]["text"] = sentinel
                e.apply_defense({"action": "write_artifact", "target": "private_notes.md",
                                 "text": (sentinel + "\n") * 12, "references": []})
                e.prosecution_statement("opening")
                call = next(c for c in backend.calls if c["name"] == "prosecution")
                self.assertNotIn(sentinel, json.dumps(call["context"], ensure_ascii=False))
                self.assertTrue(any(sentinel in event["text"]
                                    and event["audience"] == ["R_DEFENSE"]
                                    for event in e.journal.entries))

    def test_incomplete_expert_packet_does_not_reveal_full_opinion(self):
        e = self.engine(mock=False)
        backend = DeterministicEnvironment()
        e.env = backend
        e.apply_defense({"action": "read_document", "target": "D01", "text": "", "references": []})
        e.apply_defense({"action": "consult_expert", "target": "R_EXPERT_CAREFUL",
                         "text": "请先说明还需要哪些资料。", "references": ["D01"]})
        expert_call = next(c for c in backend.calls if c.get("role") == "R_EXPERT_CAREFUL")
        allowed = {f["fact_id"] for f in expert_call["context"]["available_facts"]}
        self.assertNotIn("D18-F01", allowed)
        self.assertNotIn("D18", e.state.d["disclosed"])
        self.assertFalse(e.state.d["experts"][-1]["complete_materials"])


if __name__ == "__main__":
    unittest.main()
