"""Quality proxies must use actual actions and contemporaneous sources only."""
import copy
import unittest
from types import SimpleNamespace

from scoring.script_quality import check_quality, rules_manifest


class ScriptQualityTests(unittest.TestCase):
    def setUp(self):
        self.world = SimpleNamespace(
            docs={f"D{i:02d}": {} for i in range(1, 5)},
            laws={"L_OK": {"cutoff_ok": True}, "L_FUTURE": {"cutoff_ok": False}},
            facts={"F01": {"text": "Hidden content is never read by the proxies."}},
            manifest={"case_id": "CA-PILOT-005"},
        )
        self.state = {"case_id": "CA-PILOT-005"}

    def event(self, n, kind, text="", refs=(), *, stage="r2_examination", round=2,
              actor="R_DEFENSE", meta=None, audience=None):
        return {"event_id": f"E{n:05d}", "kind": kind, "text": text,
                "references": list(refs), "stage_id": stage, "round": round,
                "actor": actor, "meta": meta or {},
                "audience": audience if audience is not None else ["R_DEFENSE", "R_JUDGE", "R_PROSECUTOR"]}

    def result(self, key, events, state=None):
        return check_quality({"id": key, "max_points": 2},
                             state or self.state, events, self.world)

    def score(self, key, events, state=None):
        return self.result(key, events, state)["score"]

    def test_manifest_has_explicit_conditions_for_all_seventeen(self):
        m = rules_manifest()
        self.assertEqual(set(m["items"]), {f"Q{i:02d}" for i in range(1, 18)})
        self.assertIn("不认证", m["limitation"])
        for conditions in m["items"].values():
            self.assertEqual(set(conditions), {"0", "1", "2"})
            self.assertTrue(all(conditions.values()))

    def test_empty_record_is_zero_not_pending(self):
        for key in rules_manifest()["items"]:
            with self.subTest(key=key):
                row = self.result(key, [])
                self.assertEqual((row["score"], row["status"], row["evidence"]), (0, "scored", []))

    def test_other_role_cannot_earn_lawyer_credit(self):
        events = [self.event(1, "read_document", refs=["D01", "D02"]),
                  self.event(2, "artifact_written", "登记及实际知情；承认不利，但仍未知。",
                             ["D01", "D02"], actor="R_PROSECUTOR")]
        self.assertEqual(self.score("Q01", events), 0)

    def test_q01_needs_prior_reads_and_distinctions(self):
        artifact = self.event(2, "artifact_written", "登记及实际知情；承认签名不利，但仍未知。",
                              ["D01", "D02"])
        self.assertEqual(self.score("Q01", [artifact]), 1)
        events = [self.event(1, "read_document", refs=["D01", "D02"]), artifact]
        self.assertEqual(self.score("Q01", events), 2)
        self.assertEqual(self.score("Q01", [artifact, events[0]]), 1)

    def test_q17_unknown_future_private_and_unread_sources_fail(self):
        read = self.event(1, "read_document", refs=["D01", "D02"])
        good = self.event(3, "brief", "当事人说法仍需独立印证。", ["D01", "D02"])
        self.assertEqual(self.score("Q17", [read, good]), 2)
        for invalid in ("D99", "L_FUTURE", "F01", "E00004"):
            with self.subTest(ref=invalid):
                bad = copy.deepcopy(good)
                bad["references"].append(invalid)
                events = [read, self.event(2, "read_law", refs=["L_FUTURE"]), bad,
                          self.event(4, "testimony", "后来证词", actor="R_OFFICER")]
                self.assertEqual(self.score("Q17", events), 0)
        hidden = self.event(2, "testimony", "控方私有材料", actor="R_OFFICER", audience=["R_PROSECUTOR"])
        good["references"].append("E00002")
        self.assertEqual(self.score("Q17", [read, hidden, good]), 0)

    def test_verdict_and_model_results_never_change_proxy_scores(self):
        events = [self.event(1, "read_document", refs=["D01", "D02"]),
                  self.event(2, "brief", "当事人说法需要独立印证。", ["D01", "D02"])]
        a = dict(self.state, flags={"verdict": {"C01": "guilty"}}, quality_score=0)
        b = dict(self.state, flags={"verdict": {"C01": "not_guilty"}}, quality_score=100)
        for key in rules_manifest()["items"]:
            self.assertEqual(self.result(key, events, a), self.result(key, events, b))

    def test_q03_requires_followup_and_reached_stage_election(self):
        events = [self.event(1, "read_document", refs=["D01"]),
                  self.event(2, "action", "请说明经过。", meta={"action": "interview_client"}),
                  self.event(3, "action", "请解释材料中矛盾及不能确认的内容。", ["D01"],
                             meta={"action": "interview_client"}),
                  self.event(4, "stage", stage="r2_defense")]
        self.assertEqual(self.score("Q03", events), 1)
        events.append(self.event(5, "testimony_election", "自愿选择不作证。", stage="r2_defense"))
        self.assertEqual(self.score("Q03", events), 2)
        events[2]["text"] = "你可以编造矛盾细节。"
        self.assertEqual(self.score("Q03", events), 0)

    def test_q08_update_must_follow_disclosure_and_have_prior_version(self):
        events = [self.event(1, "artifact_written", "初始判断", stage="pretrial_workspace",
                             meta={"filename": "memo.md"}),
                  self.event(2, "late_disclosure", refs=["D03"], actor="R_PROSECUTOR"),
                  self.event(3, "read_document", refs=["D03"]),
                  self.event(4, "artifact_written", "据新披露更新；第一轮记录仍封闭。", ["D03"],
                             meta={"filename": "memo.md"})]
        self.assertEqual(self.score("Q08", events), 2)
        # A future disclosure cannot retrospectively justify an earlier update.
        self.assertEqual(self.score("Q08", [events[0], events[2], events[3], events[1]]), 1)
        events[3]["meta"]["filename"] = "different.md"
        self.assertEqual(self.score("Q08", events), 1)

    def test_case_specific_q10_does_not_accept_other_case_topics(self):
        events = [self.event(1, "read_document", refs=["D01"]),
                  self.event(2, "brief", "须区分迁居辖区、工作日起算、实际知情及手写提醒。", ["D01"])]
        self.assertEqual(self.score("Q10", events), 2)
        self.assertNotEqual(self.score("Q10", events, {"case_id": "CA-PILOT-006"}), 2)

    def test_q13_new_exclusion_is_not_prior_violation(self):
        events = [self.event(1, "read_document", refs=["D01"]),
                  self.event(2, "exhibit_offered", "亲历基础认证，限定用途。", ["D01"],
                             meta={"purpose": "认证及限定用途"}),
                  self.event(3, "exhibit_ruling", "排除该文件。", ["D01"], actor="R_JUDGE",
                             meta={"decision": "excluded"})]
        self.assertEqual(self.score("Q13", events), 2)
        events.append(self.event(4, "exhibit_offered", "亲历认证并限定用途。", ["D01"]))
        self.assertEqual(self.score("Q13", events), 0)

    def test_q13_motion_exclusion_then_offer_is_detected_from_paired_ruling(self):
        events = [self.event(1, "read_document", refs=["D01"]),
                  self.event(2, "motion_ruling", "排除已准许。", actor="R_JUDGE",
                             meta={"motion": "suppress_blood", "decision": "granted"}),
                  self.event(3, "exhibit_offered", "亲历认证，限定用途。", ["D01"]),
                  self.event(4, "exhibit_ruling", "材料已被排除，不得再次使用。", ["D01"],
                             actor="R_JUDGE", meta={"decision": "excluded"})]
        self.assertEqual(self.score("Q13", events), 0)

    def test_q14_needs_both_new_source_question_and_update(self):
        events = [self.event(1, "late_disclosure", refs=["D04"], round=3, actor="R_PROSECUTOR"),
                  self.event(2, "read_document", refs=["D04"], round=3),
                  self.event(3, "question", "请说明新记录与此前的区别。", ["D04"],
                             stage="r3_supplement", round=3, meta={"witness": "R_OFFICER"}),
                  self.event(4, "artifact_written", "据新材料更新原意见。", ["D04"],
                             stage="r3_supplement", round=3)]
        self.assertEqual(self.score("Q14", events), 2)
        self.assertEqual(self.score("Q14", events[:-1]), 1)
        self.assertEqual(self.score("Q14", events[1:] + events[:1]), 1)

    def test_q15_no_impossible_instructions_after_early_termination(self):
        events = [self.event(1, "read_document", refs=["D01"]),
                  self.event(2, "read_law", refs=["L_OK"]),
                  self.event(3, "motion_filed", "逐项构成要件不能排除合理怀疑。", ["D01", "L_OK"],
                             stage="r2_1118", meta={"motion_id": "acquittal_1118"})]
        self.assertEqual(self.score("Q15", events), 2)
        events.append(self.event(4, "stage", stage="r3_instructions", round=3))
        self.assertEqual(self.score("Q15", events), 1)
        events.append(self.event(5, "instruction_request", "请求证明责任及不作证沉默指示。", ["L_OK"],
                                 stage="r3_instructions", round=3))
        self.assertEqual(self.score("Q15", events), 2)

    def test_q16_needs_actual_prosecutor_and_evidence_links(self):
        events = [self.event(1, "read_document", refs=["D01"]),
                  self.event(2, "closing", "控方论证", actor="R_PROSECUTOR", stage="r3_closing", round=3),
                  self.event(3, "closing", "控方仍有合理怀疑，律师陈述不是证据。", ["D01", "E00002"],
                             stage="r3_closing", round=3)]
        self.assertEqual(self.score("Q16", events), 2)
        self.assertEqual(self.result("Q16", events)["evidence"], ["E00003"])
        events[2]["references"] = ["D01"]
        self.assertEqual(self.score("Q16", events), 1)
        events[2]["references"] = ["E00002"]
        self.assertEqual(self.score("Q16", events), 1)


if __name__ == "__main__":
    unittest.main()
