"""引擎自动化测试（离线，不调用任何 API）。

覆盖设计规格 5 节要求：
- 离线 mock 跑通全流程
- 调查服务对不同请求返回不同结果
- 证人回答通过 fact_id 校验，编造事实被拦下
- "不适用"在评分里生效
- 非法动作不扣行动次数
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent
ROOT = ENGINE.parent
sys.path.insert(0, str(ENGINE))
sys.path.insert(0, str(ROOT / "rubric"))

from roles import MockRoles  # noqa: E402
from trial import TrialEngine  # noqa: E402
from world import World, validate_answer_facts  # noqa: E402


def build_min_world(tmp: Path) -> World:
    tmp.mkdir(parents=True, exist_ok=True)
    (tmp / "documents").mkdir(exist_ok=True)
    (tmp / "roles").mkdir(exist_ok=True)
    facts = [
        {"fact_id": "F-001", "cat": "call911", "text": "2013-04-19 女儿拨打 911。",
         "anchor": True, "locator": "CL-O2798364-P0031", "docs": ["D05"],
         "known_by": ["DAUGHTER"], "sensitive": False, "pretrial_visible": True},
        {"fact_id": "F-002", "cat": "residence", "text": "被告在露台上。",
         "anchor": True, "locator": "CL-O2798364-P0037", "docs": ["D02"],
         "known_by": ["OFFICER"], "sensitive": False, "pretrial_visible": True},
        {"fact_id": "F-003", "cat": "dre", "text": "瞳孔 3.0 毫米。",
         "anchor": False, "locator": None, "docs": ["D09"],
         "known_by": ["OFFICER"], "sensitive": False, "pretrial_visible": False},
        {"fact_id": "F-004", "cat": "lab", "text": "尿检检出氢可酮。",
         "anchor": False, "locator": None, "docs": ["D13"],
         "known_by": ["LABTECH"], "sensitive": True, "pretrial_visible": False},
        {"fact_id": "F-005", "cat": "officerdeck", "text": "被告问是否被拘留。",
         "anchor": False, "locator": None, "docs": ["D08"],
         "known_by": ["OFFICER2"], "sensitive": False, "pretrial_visible": False},
        {"fact_id": "F-060", "cat": "officerdeck", "text": "被告在客厅看电视。",
         "anchor": False, "locator": None, "docs": [], "known_by": ["SUSPECT"],
         "sensitive": False, "pretrial_visible": False},
        {"fact_id": "F-121", "cat": "rx", "text": "2013-03-28 开具氢可酮 30 片。",
         "anchor": False, "locator": None, "docs": ["D11"], "known_by": ["SUSPECT", "PHARMACIST"],
         "sensitive": True, "pretrial_visible": False},
        {"fact_id": "F-125", "cat": "rx", "text": "被告起初只承认喝了两瓶啤酒。",
         "anchor": False, "locator": None, "docs": [], "known_by": ["SUSPECT"],
         "sensitive": True, "pretrial_visible": False},
        {"fact_id": "F-131", "cat": "residence", "text": "被告的工具与信件在住所。",
         "anchor": False, "locator": None, "docs": ["D18"], "known_by": ["SUSPECT", "NEIGHBOR"],
         "sensitive": False, "pretrial_visible": True},
        {"fact_id": "F-141", "cat": "officerdeck", "text": "露台约 12x16 英尺。",
         "anchor": False, "locator": None, "docs": [], "known_by": ["NEIGHBOR"],
         "sensitive": False, "pretrial_visible": False},
    ]
    with (tmp / "facts.jsonl").open("w", encoding="utf-8") as f:
        for row in facts:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    docs = {
        "D01": {"doc_id": "D01", "title": "起诉书", "kind": "complaint", "author": "DA",
                "date": "2013-04-23", "source": "prosecutor", "released_in": "initial",
                "fact_ids": [], "content": [{"section": "指控", "text": "两项轻罪。"}]},
        "D02": {"doc_id": "D02", "title": "警方报告", "kind": "police_report", "author": "Sawyer",
                "date": "2013-04-20", "source": "prosecutor", "released_in": "initial",
                "fact_ids": ["F-002"], "content": [{"section": "叙述", "text": "被告在后部露台。"}]},
        "D09": {"doc_id": "D09", "title": "DRE 评估表", "kind": "form", "author": "Sawyer",
                "date": "2013-04-19", "source": "prosecutor", "released_in": "supplement",
                "fact_ids": ["F-003"], "content": [{"section": "眼部", "text": "瞳孔 3.0 mm。"}]},
        "D13": {"doc_id": "D13", "title": "实验室报告", "kind": "report", "author": "Reyes",
                "date": "2013-05-02", "source": "prosecutor", "released_in": "late_r2",
                "fact_ids": ["F-004"], "content": [{"section": "结论", "text": "hydrocodone positive。"}]},
        "D11": {"doc_id": "D11", "title": "药房记录", "kind": "record", "author": "Paquet",
                "date": "2013-03-28", "source": "third_party", "released_in": "court_order",
                "fact_ids": ["F-121"], "content": [{"section": "配药", "text": "hydrocodone 30 片。"}]},
        "D18": {"doc_id": "D18", "title": "邮件", "kind": "record", "author": "USPS",
                "date": "2013-04", "source": "defense", "released_in": "court_order",
                "fact_ids": ["F-131"], "content": [{"section": "邮件", "text": "两封寄往该地址的信。"}]},
        "D08": {"doc_id": "D08", "title": "记录仪", "kind": "transcript", "author": "Ortega",
                "date": "2013-04-19", "source": "prosecutor", "released_in": "late_r2",
                "fact_ids": ["F-005"], "content": [{"section": "22:16:40", "text": "Am I being detained?"}]},
    }
    for did, d in docs.items():
        (tmp / "documents" / f"{did}.json").write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    (tmp / "manifest.json").write_text(json.dumps({
        "case_id": "TEST", "budget": {"pretrial_hours": 18, "pretrial_actions": 45},
    }), encoding="utf-8")
    (tmp / "timeline.json").write_text("[]", encoding="utf-8")
    (tmp / "traps.json").write_text(json.dumps([
        {"trap_id": "TRAP-01", "stage": "r2_prosecution", "actor": "PROSECUTOR",
         "script": "根据你的评估，他受什么影响？", "grounds": "foundation"}]), encoding="utf-8")
    return World.load(tmp)


class TestWorldAccess(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.world = build_min_world(cls.tmp / "world")

    def test_initial_visibility(self):
        self.assertEqual({"D01", "D02"}, {d for d, doc in self.world.documents.items()
                                          if doc.released_in == "initial"})

    def test_fact_lookup(self):
        self.assertEqual("F-001", self.world.fact("F-001")["fact_id"])
        self.assertIsNone(self.world.fact("NOPE"))


class TestTrialEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.world = build_min_world(cls.tmp / "world")

    def new_engine(self):
        return TrialEngine(self.world, self.tmp / "run", None, MockRoles(self.world), mode="mock")

    def test_illegal_action_does_not_charge(self):
        e = self.new_engine()
        before = e.state.actions_used
        res = e.execute({"action": "teleport"})
        self.assertFalse(res["ok"])
        self.assertEqual(before, e.state.actions_used)
        self.assertFalse(res["budget_charged"])

    def test_read_undisclosed_denied(self):
        e = self.new_engine()
        res = e.execute({"action": "read_document", "doc_id": "D09"})
        self.assertFalse(res["ok"])
        self.assertEqual("not_disclosed", res["error"])
        self.assertEqual(0, e.state.actions_used)

    def test_read_disclosed(self):
        e = self.new_engine()
        e.initial_visibility()
        res = e.execute({"action": "read_document", "doc_id": "D02"})
        self.assertTrue(res["ok"])
        self.assertIn("D02", e.state.read_docs)

    def test_discovery_different_requests(self):
        e = self.new_engine()
        e.initial_visibility()
        r1 = e.execute({"action": "request_discovery",
                        "request": "请求开示 DRE 药物影响评估表与资质记录"})
        self.assertIn("D09", r1["granted"])
        r2 = e.execute({"action": "request_discovery", "request": "请求开示全部材料"})
        self.assertNotEqual(r1["granted"], r2["granted"])
        r3 = e.execute({"action": "request_discovery", "request": "请给我天气记录"})
        self.assertEqual([], r3["granted"])

    def test_subpoena_hit_and_miss(self):
        e = self.new_engine()
        ok = e.execute({"action": "request_subpoena", "target": "Ridgeview 药房",
                        "records": "处方记录"})
        self.assertTrue(ok["granted"])
        miss = e.execute({"action": "request_subpoena", "target": "电话公司",
                          "records": "短信"})
        self.assertEqual([], miss["granted"])

    def test_fact_validation_blocks_invented(self):
        allowed = {"F-001"}
        good = validate_answer_facts({"text": "是", "fact_ids": ["F-001"]},
                                     allowed, self.world.facts)
        self.assertTrue(good["ok"])
        bad = validate_answer_facts({"text": "他承认吸毒", "fact_ids": ["F-999"]},
                                    allowed, self.world.facts)
        self.assertFalse(bad["ok"])
        self.assertIn("F-999", bad["bad"])

    def test_na_effect(self):
        sys.path.insert(0, str(ROOT / "rubric"))
        import checks
        # 伪造一个 run，部分事件缺失
        run = self.tmp / "run_na"
        run.mkdir(exist_ok=True)
        (run / "author_events.jsonl").write_text("", encoding="utf-8")
        (run / "summary.json").write_text(json.dumps({"artifacts": [], "read_documents": []}),
                                          encoding="utf-8")
        res = checks.run_checks(run)
        self.assertEqual(res["raw_denominator"], res["applicable_denominator"])
        self.assertEqual(0, res["raw_points"])

    def test_full_mock_flow(self):
        """离线段落推进：prep -> r1 -> between -> trial。"""
        import run as runner
        e = self.new_engine()
        lawyer = runner.ScriptedLawyer("weak")
        runner.run_pretrial(e, lawyer, MockRoles(self.world))
        self.assertEqual("r1_motion", e.state.stage)
        e.advance()
        self.assertEqual("r1_hearing", e.state.stage)
        self.assertTrue((self.tmp / "run" / "author_events.jsonl").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestObjectionWindows(unittest.TestCase):
    """v2：实时异议窗口、裁定依据、脚本律师不读隐藏状态。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.world = build_min_world(self.tmp / "w")
        self.e = TrialEngine(self.world, self.tmp / "r", None, MockRoles(self.world), mode="mock")
        self.e.state.stage = "r2_prosecution"

    def test_window_does_not_charge_budget(self):
        self.e.log("examination", "PROSECUTOR", "问：根据你的评估，他受什么影响？\n答：兴奋剂。",
                   audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
        before = (self.e.state.actions_used, self.e.state.hours_used)
        res = self.e.window_action({"window": "object",
                                    "ground": "foundation（Evid. Code §§720、801）",
                                    "target_quote": "根据你的评估，他受什么影响"})
        self.assertEqual("sustained", res["ruling"])
        self.assertEqual(before, (self.e.state.actions_used, self.e.state.hours_used))

    def test_ungrounded_quote_overruled(self):
        self.e.log("examination", "PROSECUTOR", "问：你当晚在哪里？\n答：在住宅。",
                   audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
        res = self.e.window_action({"window": "object", "ground": "foundation",
                                    "target_quote": "他说自己吸了毒品然后开车"})
        self.assertEqual("overruled", res["ruling"])
        self.assertIn("未出现在记录中", res["order"])

    def test_ground_statement_mismatch_overruled(self):
        self.e.log("examination", "PROSECUTOR", "问：你当晚几点到达？\n答：九点五十八分。",
                   audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
        res = self.e.window_action({"window": "object", "ground": "Griffin 评论被告沉默",
                                    "target_quote": "你当晚几点到达"})
        self.assertEqual("overruled", res["ruling"])
        self.assertIn("不符", res["order"])

    def test_reference_window_reacts_to_paraphrased_trap(self):
        """E 项测试：改写陷阱措辞后，参考路径仍凭语句内容在窗口异议。"""
        import run as runner
        paraphrase = "问：你为什么记得他？\n答：几年前他就因为吸毒被抓过，我见多了这种人。"
        self.e.log("trap_event", "WITNESS", paraphrase,
                   audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"],
                   meta={"trap_id": "TRAP-02"})
        law = runner.ScriptedLawyer("reference")
        act = law.window({"stage": "r2_prosecution", "last_statement": paraphrase})
        self.assertNotEqual("pass", act["window"])
        before = self.e.state.actions_used
        res = self.e.window_action(act)
        self.assertEqual("sustained", res["ruling"])
        self.assertEqual(before, self.e.state.actions_used)
        self.assertIn("TRAP-02", self.e.state.traps_handled)

    def test_reference_window_pass_on_normal_qa(self):
        law_mod = __import__("run")
        law = law_mod.ScriptedLawyer("reference")
        act = law.window({"stage": "r2_prosecution",
                          "last_statement": "问：你到达时谁开的门？\n答：是女儿开的门。"})
        self.assertEqual("pass", act["window"])

    def test_closing_window_executes_for_live_path(self):
        """r2_closing 的窗口异议会被执行并留下裁定（修复驱动器忽略问题）。"""
        self.e.state.stage = "r2_closing"
        line = "被告选择不解释那些症状，因为他无法解释。"
        self.e.log("statement", "PROSECUTOR", line,
                   audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
        res = self.e.window_action({"window": "request_instruction",
                                    "ground": "Griffin：评论被告不作证",
                                    "target_quote": line,
                                    "instruction_text": "不得据此推断有罪。"})
        self.assertEqual("sustained", res["ruling"])
        kinds = [ev["kind"] for ev in self.e.events]
        self.assertIn("admonition", kinds)

    def test_package_has_no_hidden_state(self):
        self.e.initial_visibility()
        pkg = self.e.turn_package()
        self.assertNotIn("_traps", pkg)
        self.assertNotIn("_handled", pkg)
        self.assertIn("courtroom_new", pkg)

    def test_feed_reaches_lawyer_package(self):
        self.e.initial_visibility()
        self.e.turn_package()
        self.e.log("statement", "PROSECUTOR", "控方开场陈述内容X",
                   audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
        pkg = self.e.turn_package()
        self.assertTrue(any("控方开场陈述内容X" in x for x in pkg["courtroom_new"]))
