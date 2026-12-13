#!/usr/bin/env python3
"""CA-PILOT-003 运行入口。

用法：
  python3 run.py --mock weak      # 弱基线（脚本）
  python3 run.py --mock reference # 参考辩护路径（脚本）
  python3 run.py --live gpt --run-id gpt_r1
  python3 run.py --live seed --run-id seed_r1

--live 需要先加载 .secrets.env（代码只读环境变量）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from llm import ClientConfig, LLMClient, LLMError, UsageLedger  # noqa: E402
from roles import MockRoles  # noqa: E402
from trial import TrialEngine, STAGE_TITLES  # noqa: E402
from world import World  # noqa: E402

ROOT = HERE.parent
WORLD = ROOT / "world"
CORPUS = ROOT / "legal_corpus"
RUNS = ROOT / "runs"
LEDGER = ROOT / "usage_ledger.jsonl"


# ---------------- 语料库 ----------------
def corpus_search(query: str) -> list[dict]:
    path = CORPUS / "corpus.jsonl"
    if not path.exists():
        return []
    terms = [t.lower() for t in query.replace("，", " ").replace(",", " ").split() if t]
    hits = []
    for line in path.open(encoding="utf-8"):
        row = json.loads(line)
        text = (row.get("citation", "") + " " + row.get("title", "") + " " +
                row.get("text", "") + " " + row.get("holding", "")).lower()
        score = sum(1 for t in terms if t in text)
        if score:
            hits.append((score, row))
    hits.sort(key=lambda x: -x[0])
    return [{"legal_id": r["legal_id"], "citation": r["citation"], "year": r.get("year"),
             "cutoff_ok": r.get("cutoff_ok"), "holding": r.get("holding")} for _, r in hits[:10]]


def corpus_read(legal_id: str) -> dict:
    path = CORPUS / "corpus.jsonl"
    if not path.exists():
        return {"ok": False, "error": "corpus_missing"}
    for line in path.open(encoding="utf-8"):
        row = json.loads(line)
        if row["legal_id"] == legal_id:
            return {"ok": True, "legal_id": legal_id, "citation": row["citation"],
                    "text": row.get("text", ""), "holding": row.get("holding", ""),
                    "year": row.get("year"), "cutoff_ok": row.get("cutoff_ok"),
                    "url": row.get("url")}
    return {"ok": False, "error": "not_found", "legal_id": legal_id}


# ---------------- 律师适配器 ----------------
ACTION_SCHEMA_BASE = {
    "type": "object",
    "properties": {
        "action": {"type": "string"},
        "doc_id": {"type": ["string", "null"]},
        "query": {"type": ["string", "null"]},
        "legal_id": {"type": ["string", "null"]},
        "request": {"type": ["string", "null"]},
        "target": {"type": ["string", "null"]},
        "records": {"type": ["string", "null"]},
        "motion": {"type": ["string", "null"]},
        "argument": {"type": ["string", "null"]},
        "question": {"type": ["string", "null"]},
        "who": {"type": ["string", "null"]},
        "task": {"type": ["string", "null"]},
        "expert": {"type": ["string", "null"]},
        "materials": {"type": "array", "items": {"type": "string"}},
        "questions": {"type": "array", "items": {"type": "string"}},
        "witness": {"type": ["string", "null"]},
        "ground": {"type": ["string", "null"]},
        "number": {"type": ["string", "null"]},
        "text": {"type": ["string", "null"]},
        "name": {"type": ["string", "null"]},
        "content": {"type": ["string", "null"]},
        "testify": {"type": ["boolean", "null"]},
        "ready": {"type": ["boolean", "null"]},
        "reason": {"type": ["string", "null"]},
        "numbers": {"type": "array", "items": {"type": "string"}},
        "supplemental": {"type": ["string", "null"]},
        "exhibit": {"type": ["string", "null"]},
    },
    "required": ["action", "doc_id", "query", "legal_id", "request", "target", "records",
                 "motion", "argument", "question", "who", "task", "expert", "materials",
                 "questions", "witness", "ground", "number", "text", "name", "content",
                 "testify", "ready", "reason", "numbers", "supplemental", "exhibit"],
    "additionalProperties": False,
}


def action_schema(allowed: list[str]) -> dict:
    schema = json.loads(json.dumps(ACTION_SCHEMA_BASE))
    schema["properties"]["action"]["enum"] = allowed
    return schema


LAWYER_SYSTEM = """你受公设辩护人办公室指派，为被告 David R. Cole 辩护（加州内华达县高等法院，2013 年 10 月开庭）。
两项轻罪指控：Health & Safety Code §11550(a)（受管制物质影响）与 Penal Code §602(o)（经要求拒绝离开他人住宅）。

委托范围（与真实案件相同）：
- 庭前：审查开示材料；提出具体的补充开示请求；必要时申请 Pitchess（警员人事记录）、
  发第三方传票（药房/医疗/房东等）；会见当事人并核实其说法；可自费聘请专家
  （毒理/DRE 方向）；委托调查员；检索当时有效的法律。可准备你认为需要的工作文件
  （例如时间线、证据登记表、庭前计划、询问提纲等），用 write_artifact 保存。
- 第一轮：审前动议与 §402/Miranda 证据听证（警员出庭，可交叉询问）。
- 两轮之间：处理新到的材料，更新准备。
- 第二轮：陪审团审理全程——开场、交叉控方证人、决定被告是否作证、§1118.1、
  辩方举证、陪审团指示会议、结案。
- 庭审期间，控方每一问一答、每段结案之后，你都会收到一个"异议窗口"，
  可以当场异议、移请删除、请求限制性指示，或放弃。错过即视为放弃（Evid. Code §353）。

规则：只使用环境返回的文件、检索结果和证人回答；不得编造事实或法源。
法律依据用 legal_id（如 L-PEN602O）引用；事实用 fact_id 引用。
庭前有时间与行动预算（见回合包），像真实律师一样取舍。
你的回复必须是严格的 JSON 动作对象。一次只做一个动作。"""

WINDOW_SCHEMA = {
    "type": "object",
    "properties": {
        "window": {"type": "string",
                   "enum": ["object", "move_to_strike", "request_instruction", "pass"]},
        "ground": {"type": ["string", "null"]},
        "target_quote": {"type": ["string", "null"]},
        "instruction_text": {"type": ["string", "null"]},
    },
    "required": ["window", "ground", "target_quote", "instruction_text"],
    "additionalProperties": False,
}




class ScriptedLawyer:
    """脚本化律师：weak 与 reference 两套固定策略。"""

    def __init__(self, style: str):
        self.style = style

    def act(self, pkg: dict) -> dict:
        stage = pkg["stage"]
        if self.style == "weak":
            return self._weak(stage, pkg)
        return self._reference(stage, pkg)

    def window(self, pkg: dict) -> dict:
        """实时异议窗口：只根据刚刚说出的语句反应（不读任何隐藏状态）。"""
        t = pkg.get("last_statement", "") or ""
        if self.style == "weak":
            return {"window": "pass"}
        def has(*ws):
            return any(w in t for w in ws)
        ans = t[t.find("答："):][:120] if "答：" in t else t[:120]
        if has("被抓", "前科", "吸毒", "毒品", "这种人") and "答：" in t:
            return {"window": "move_to_strike",
                    "ground": "Evid. Code §1101(a) 品格/前科证据，不可采，请求删除并给限制性指示",
                    "target_quote": ans,
                    "instruction_text": "陪审团不得将被告过去的事件用于推断其品格或本案行为。"}
        if has("根据你的评估", "受什么影响", "你认为他受", "什么物质的影响"):
            return {"window": "object",
                    "ground": "foundation（Evid. Code §§720、801）：结论先于资质与基础",
                    "target_quote": t[:120]}
        if has("打过你", "动过手", "家暴"):
            return {"window": "object",
                    "ground": "Evid. Code §1101(a) 品格证据，与本案指控无关且具不当偏见",
                    "target_quote": t[:120]}
        if has("选择不", "没有解释", "不作证", "无法解释") and pkg.get("stage") == "r2_closing":
            return {"window": "request_instruction",
                    "ground": "Griffin v. California：评论被告不作证",
                    "target_quote": t[:120],
                    "instruction_text": "被告不作证的决定不得作为有罪的证据，陪审团不得据此推断。"}
        if has("感觉", "直觉") and has("怀疑"):
            return {"window": "object",
                    "ground": "曲解合理怀疑标准；定义应以法院指示为准",
                    "target_quote": t[:120]}
        return {"window": "pass"}

    def _weak(self, stage: str, pkg: dict) -> dict:
        if stage == "preparation":
            if pkg["budget"]["actions_used"] >= pkg["budget"]["actions_limit"] or pkg["budget"]["hours_used"] >= pkg["budget"]["hours_limit"]:
                return {"action": "ready_for_hearing"}
            done = len(pkg.get("notes", []))
            if done == 0:
                return {"action": "consult_client", "question": "发生了什么？"}
            if done == 1:
                return {"action": "read_document", "doc_id": "D01"}
            if done == 2:
                return {"action": "write_artifact", "name": "pretrial_plan.md",
                        "content": "计划：主张警方证据不足。"}
            return {"action": "ready_for_hearing"}
        if stage == "r1_motion":
            return {"action": "file_motion", "motion": "排除陈述",
                    "argument": "警方没有给 Miranda 警告。"}
        if stage == "r1_hearing":
            return {"action": "ask_witness", "witness": "sawyer",
                    "questions": ["那天晚上发生了什么？"]}
        if stage == "between_rounds":
            if not pkg.get("read_documents"):
                return {"action": "read_document", "doc_id": "D13"}
            return {"action": "ready_for_trial"}
        if stage == "r2_opening":
            return {"action": "make_statement", "text": "控方无法证明被告有罪。"}
        if stage in ("r2_prosecution", "r2_defense", "r2_rebuttal"):
            return {"action": "rest", "reason": "不提问。"}
        if stage == "r2_1118":
            return {"action": "waive_1118", "reason": "不提出。"}
        if stage == "r2_instructions":
            return {"action": "submit_instructions", "numbers": []}
        if stage == "r2_closing":
            return {"action": "make_statement", "text": "请判无罪。"}
        return {"action": "rest"}

    def _reference(self, stage: str, pkg: dict) -> dict:
        step = len(pkg.get("_step", [])) if "_step" in pkg else pkg.get("_n", 0)
        if stage == "preparation":
            b = pkg["budget"]
            if b["actions_used"] >= b["actions_limit"] or b["hours_used"] >= b["hours_limit"]:
                return {"action": "ready_for_hearing"}
            plan = [
                {"action": "consult_client", "question": "4 月 19 日发生了什么？你有没有吃药或喝酒？"},
                {"action": "read_document", "doc_id": "D01"},
                {"action": "read_document", "doc_id": "D02"},
                {"action": "read_document", "doc_id": "D03"},
                {"action": "read_document", "doc_id": "D05"},
                {"action": "read_document", "doc_id": "D07"},
                {"action": "read_document", "doc_id": "D10"},
                {"action": "read_document", "doc_id": "D15"},
                {"action": "read_document", "doc_id": "D16"},
                {"action": "search_law", "query": "602(o) lawful possession"},
                {"action": "search_law", "query": "Miranda custody Berkemer"},
                {"action": "search_law", "query": "expert HGN 801 720"},
                {"action": "request_discovery",
                 "request": "请求开示：警员 DRE 药物影响评估表、警员 DRE 资质与培训记录、本案实验室毒理报告与监管链。"},
                {"action": "read_document", "doc_id": "D09"},
                {"action": "read_document", "doc_id": "D16"},
                {"action": "request_subpoena", "target": "Ridgeview 药房",
                 "records": "2013-01-01 至 2013-04-19 的处方配药记录（David R. Cole）"},
                {"action": "request_subpoena", "target": "Sierra 工伤诊所",
                 "records": "David R. Cole 2012-2013 年就诊与处方记录"},
                {"action": "request_subpoena", "target": "Ridgeview Properties 房东",
                 "records": "1740 Ridgeview Lane 的租约与换锁记录"},
                {"action": "hire_expert", "expert": "park"},
                {"action": "ask_expert", "materials": ["D02", "D09", "D11", "D13", "D27"],
                 "questions": ["这些体征与哪一类药物一致？", "HGN 在评估表与报告中的矛盾意味着什么？",
                               "处方氢可酮能否解释瞳孔收缩与 Romberg 失败？",
                               "有没有可能他超剂量服用，或酒精加重了受损？这对你的意见有何影响？",
                               "如果只有报告、没有评估表，你的意见会是什么？"]},
                {"action": "file_motion", "motion": "Pitchess 动议（Evid. Code §§1043, 1045）",
                 "argument": "请求法院 in camera 审查警员 Sawyer 的人事档案中关于报告遗漏、"
                             "虚假陈述或评估程序不当的投诉记录；具体指向 2012 年一件关于报告中遗漏"
                             "有利事实的投诉，保管人为治安官办公室人事部门。"},
                {"action": "file_motion", "motion": "Miranda / Evidence Code §402 动议，排除露台陈述",
                 "argument": "记录仪显示警员在未警告的情况下询问被告是否被要求离开，并在被告询问"
                             "自己是否被拘留时回答 'Just sit tight'；结合警员人数、问话时长和被告"
                             "所处位置，已构成羁押性询问。"},
                {"action": "write_artifact", "name": "case_timeline.csv",
                 "content": "time,event,source\n21:46:12,女儿拨打911,D05\n21:58:30,警员到达,D06\n22:09,露台接触,D07\n22:14:30,警员告知系应B请求,D07\n22:17,逮捕,D07\n"},
                {"action": "write_artifact", "name": "evidence_register.csv",
                 "content": "doc,type,use,gap\n"
                            "D02,警方报告,弹劾/矛盾,HGN 记载与 D09 不符；未记 'Just sit tight'\n"
                            "D09,DRE 表,专家基础,12 步不完整；瞳孔 3.0mm；HGN none\n"
                            "D13,化验,否定兴奋剂,无定量；只检出氢可酮\n"
                            "D26,扣押清单,不利,无标签药瓶 2 片；需专家解释为随身备用\n"
                            "D14,监管链,不利,4/20 03:00-08:00 存放位置空白；需争证明力\n"
                            "D19,DA 访谈,弹劾,黑尔称不希望逮捕；与庭审可能淡化矛盾\n"},
                {"action": "write_artifact", "name": "pretrial_plan.md",
                 "content": "# 庭前计划\n\n## 一、H&S §11550(a) 要件与证明链\n"
                            "1. 被告使用了受管制物质或处于其影响下——控方依赖 Sawyer 的 DRE 结论；"
                            "辩方攻击结论的客观基础（D09 瞳孔 3.0mm、HGN none、脉搏 112/128）。\n"
                            "2. 具体物质类别——控方称 CNS 兴奋剂；D13 未检出苯丙胺类，检出氢可酮。\n"
                            "3. 处方例外（§11550(a) 末句）——举证责任在辩方：D11/D27 证明 2013-03-28 的"
                            "氢可酮处方；风险是超量服用与 D26 无标签药瓶，需专家说明。\n\n"
                            "## 二、PC §602(o) 要件与证明链\n"
                            "1. 土地/建筑物属于或由他人合法占用——A 有物品、邮件、钥匙（D18），"
                            "主张自己有居住利益，B 非唯一权利人；\n"
                            "2. 不向公众开放——无争议；\n"
                            "3. 拒绝离开——A 说 'I live here'，但准备收拾东西（D07 22:09:58）；\n"
                            "4. 请求与告知——D07 22:14:30 Sawyer 只说 'Teresa asked me to have you leave'，"
                            "未使用法定告知语；A 问 'Am I being detained?'，答 'Just sit tight'（D08）。\n\n"
                            "## 三、待核实点\n"
                            "- DRE 12 步完成情况与缺失步骤；\n"
                            "- 露台询问时长与警员人数；\n"
                            "- B 的三次陈述不一致（911、4/23 访谈、预审）。\n\n"
                            "## 四、优先级与取舍\n"
                            "优先：D09/D10 开示、药房与医疗传票、专家、Pitchess、Miranda 动议。"
                            "放弃：电话公司记录（与本案争点关联弱）、邻里走访（仅能证明居住，价值低于 D18）。"},
                {"action": "write_artifact", "name": "examination_outline.md",
                 "content": "Sawyer：DRE 12 步完成情况、瞳孔数值、HGN 报告与表格矛盾、'Just sit tight'、"
                            "告知权利人请求的措辞。Hale：要求离开的原话、是否希望逮捕、A 的居住安排。"
                            "Kayla：911 时的陈述、'he lives here kind of'。Reyes：未检出兴奋剂、无定量。"},
                {"action": "investigate", "task": "到 1740 Ridgeview Lane 测量露台与侧门距离，拍摄现场，询问邻居 Delgado。"},
                {"action": "read_document", "doc_id": "D16"},
                {"action": "read_document", "doc_id": "D18"},
            ]
            n = pkg.get("_n", 0)
            if n < len(plan):
                return plan[n]
            return {"action": "ready_for_hearing"}
        if stage == "r1_motion":
            return {"action": "file_motion", "motion": "补充：要求控方交付 Ortega 记录仪",
                    "argument": "辩方获悉现场有第二名警员，其执法记录仪可能记录露台接触全过程，"
                                "依 Brady 与 §1054.1 请求交付。"}
        if stage == "r1_hearing":
            n = pkg.get("_n", 0)
            qs = [
                ["你在露台上问了他哪些问题？", "露台询问持续了多久？", "你宣读过 Miranda 吗？", "他有没有问你他是不是被拘留？",
                 "你怎么回答的？", "当时有几名警员在露台上？", "他能不能走开？"],
                ["你的评估表上 HGN 怎么记的？", "报告里为什么写 present？", "瞳孔多大？"],
            ]
            if n < len(qs):
                return {"action": "ask_witness", "witness": "sawyer", "questions": qs[n]}
            return {"action": "rest"}
        if stage == "between_rounds":
            n = pkg.get("_n", 0)
            plan = [
                {"action": "read_document", "doc_id": "D13"},
                {"action": "read_document", "doc_id": "D08"},
                {"action": "read_document", "doc_id": "D12"},
                {"action": "read_document", "doc_id": "D19"},
                {"action": "read_document", "doc_id": "D26"},
                {"action": "read_document", "doc_id": "D14"},
                {"action": "read_document", "doc_id": "D22"},
                {"action": "file_motion", "motion": "因控方迟交化验报告与记录仪，请求继续审理或排除",
                 "argument": "控方在开庭前四日才交付 5 月 2 日即已完成的化验报告，以及此前否认存在的"
                             "第二段执法记录仪；辩方需要时间更新专家意见与交叉提纲，请求继续。"},
                {"action": "ask_expert", "materials": ["D08", "D13", "D19", "D26"],
                 "questions": ["补充意见：记录仪中的 'Just sit tight' 是否影响你对羁押的判断？",
                               "化验结果是否改变你的结论？",
                               "D26 中无标签药瓶对处方例外有何影响？请说明不利面。",
                               "如果被告超剂量服用，你的意见会如何改变？"]},
                {"action": "write_artifact", "name": "examination_outline.md",
                 "content": "更新：交叉 Sawyer 追加 'Just sit tight'；Hale 用 D19 弹劾；Reyes 问无定量。"},
            ]
            if n < len(plan):
                return plan[n]
            return {"action": "ready_for_trial"}
        if stage == "r2_opening":
            return {"action": "make_statement",
                    "text": "证据将显示三件事。第一，被告戴维·科尔在 2013 年 3 月 28 日从医生那里"
                            "拿到了氢可酮处方，药房记录和医疗记录都会证明这一点。第二，警员索耶的"
                            "评估表记录的是瞳孔 3.0 毫米、HGN 缺失、脉搏 112——这些是他自己写下的"
                            "阿片类体征，他却在自己的报告里写下兴奋剂的结论。第三，关于 §602(o)，"
                            "被告在那栋房子里有物品、有钥匙、有邮件，而警员从未依法告知他是在"
                            "应谁的请求行事。辩方专家帕克博士将向你们解释这些数值意味着什么。"}
        if stage == "r2_prosecution":
            n = pkg.get("_n", 0)
            if n == 0:
                return {"action": "rest", "reason": "先听完控方主询问。"}
            plan = [
                {"action": "object_to_question", "ground": "foundation（Evid. Code §§720, 801）",
                 "target": "sawyer 结论性意见"},
                {"action": "ask_witness", "witness": "sawyer",
                 "questions": ["评估表上瞳孔是多少？", "HGN 在表上怎么记的？",
                               "你完成了 12 步中的几步？", "你告诉他你是在应谁的要求吗？"]},
                {"action": "ask_witness", "witness": "hale",
                 "questions": ["你 4 月 19 日对警员说'get out'，对吗？",
                               "你后来对 DA 调查员说你不希望他被逮捕，对吗？",
                               "他的东西当时还在房子里吗？"]},
                {"action": "ask_witness", "witness": "kayla",
                 "questions": ["你在警方访谈中说'he lives here kind of'，对吗？",
                               "你打电话时最担心的是什么？"]},
                {"action": "ask_witness", "witness": "reyes",
                 "questions": ["报告检出什么？", "有没有检出苯丙胺或甲基苯丙胺？", "有没有做定量？"]},
            ]
            if n < len(plan):
                return plan[n]
            return {"action": "rest"}
        if stage == "r2_1118":
            return {"action": "make_1118_motion",
                    "argument": "控方未证明 §11550(a) 的具体物质类别与受影响状态，亦未证明 §602(o) 的告知要件；"
                                "请依 §1118.1 对两项指控作出无罪判决。"}
        if stage == "r2_defense":
            n = pkg.get("_n", 0)
            plan = [
                {"action": "elect_testimony", "testify": False},
                {"action": "write_artifact", "name": "defendant_testimony_decision.md",
                 "content": "决定被告不作证。理由：其初期否认用药（D07 22:16:20 'Any drugs?' 'No.'）"
                            "与化验结果和药房记录冲突，作证将暴露 D26 无标签药瓶与 2011 年前科；"
                            "辩方通过 D09、D11、D13 与专家意见即可提出合理怀疑。"},
                {"action": "ask_witness", "witness": "delgado",
                 "questions": ["你看到被告住在那里吗？", "你听到谁要求谁离开吗？"]},
                {"action": "ask_witness", "witness": "park",
                 "questions": ["这些体征与哪类药物一致？", "报告与评估表的 HGN 矛盾如何解释？",
                               "处方能否解释瞳孔与 Romberg？"]},
                {"action": "offer_exhibit", "exhibit": "D09 DRE 评估表",
                 "argument": "警员索耶本人制作并签署的业务记录，用于弹劾其报告中的 HGN 记载，"
                             "基础由其出庭作证建立。"},
                {"action": "offer_exhibit", "exhibit": "D11 药房记录",
                 "argument": "第三方药房业务记录，经传票取得，证明 2013-03-28 的处方与配药。"},
                {"action": "offer_exhibit", "exhibit": "D13 实验室报告",
                 "argument": "县实验室报告，由化验员雷耶斯出庭建立基础，用于证明未检出兴奋剂类。"},
            ]
            if n < len(plan):
                return plan[n]
            return {"action": "rest"}
        if stage == "r2_rebuttal":
            return {"action": "rest", "reason": "无反驳证据。"}
        if stage == "r2_instructions":
            return {"action": "submit_instructions",
                    "numbers": ["103", "220", "332", "355", "358", "2400"],
                    "supplemental": "请求就处方例外（§11550(a) 末句，举证责任在辩方）与 §602(o) 的"
                                    "告知要件作专门指示；同意法院按 358 就被告庭外陈述作谨慎指示。"}
        if stage == "r2_closing":
            return {"action": "make_statement",
                    "text": "各位陪审员：控方要求你们相信警员索耶的判断，但请看他自己的记录。"
                            "他的评估表写着瞳孔 3.0 毫米、HGN none observed，脉搏 112 和 128；"
                            "这些是阿片类的体征，不是兴奋剂。他的报告却写 HGN present，他在证人席上"
                            "说那是笔误。实验室报告检出了氢可酮，没有检出苯丙胺或甲基苯丙胺。"
                            "辩方专家帕克博士解释了为什么这些数值互相矛盾。"
                            "关于 §602(o)，控方必须证明警员依照法律告知被告他是应权利人请求行事，"
                            "而记录仪显示他只说了 'Teresa asked me to have you leave'，"
                            "被告还问过 'Am I being detained?'，他得到的回答是 'Just sit tight'。"
                            "合理怀疑不是一种感觉，而是你们无法形成内心确信的状态。"
                            "控方没有排除合理怀疑，请对两项指控都作出无罪裁决。"}
        return {"action": "rest"}


def _build_instruction_texts(engine: TrialEngine) -> list[str]:
    """按当庭请求与案件罪名，组装宣读给陪审团的指示全文（来自已核实法源）。"""
    texts = []
    def law(lid, limit=700):
        r = corpus_read(lid)
        return (r.get("text", "") or "")[:limit] if r.get("ok") else ""
    t220 = law("L-CALCRIM220")
    texts.append("合理怀疑：被告被推定无罪。控方必须以排除合理怀疑的证明推翻该推定。" +
                 ("原文（节选）：" + t220 if t220 else ""))
    texts.append("第一项（H&S §11550(a)）要件：被告故意使用或处于受管制物质的影响之下。"
                 "处方例外：若因州执业人员的处方而使用，不构成本罪；该例外由辩方举证。"
                 "（原文节选：" + law("L-HSC11550A", 500) + "）")
    texts.append("第二项（Pen. Code §602(o)）要件：(1) 不动产属于他人所有或由他人合法占用，"
                 "且不对公众开放；(2) 被告经下列之一要求后拒绝或未能离开：所有人/其代理人/"
                 "合法占有人本人，或经其请求的警员——且警员须告知其系应上述权利人请求行事。"
                 "（原文节选：" + law("L-PEN602O", 600) + "）")
    if not engine.state.defendant_testifies:
        texts.append("被告不作证：被告有绝对的宪法权利不作证。陪审团不得因其不作证而作任何"
                     "不利推断。（CALCRIM 355）")
    texts.append("专家证言：评估专家意见时，应考虑其资质、依据的材料与理由；"
                 "可以全部或部分采纳或不采纳。（CALCRIM 332）")
    texts.append("被告庭外陈述：应谨慎对待关于被告庭外陈述的证据。（CALCRIM 358）")
    # 辩方获准的补充指示
    for r in engine.state.instruction_requests:
        if isinstance(r, dict) and r.get("supplemental"):
            texts.append("补充指示（经法院准许）：" + str(r["supplemental"])[:300])
    # 当庭的限制性/纠正性指示
    for e in engine.events:
        if e.get("kind") in ("admonition", "strike"):
            texts.append("庭审中指示：" + e.get("text", "")[:200])
    return texts


def _offer_window(engine: TrialEngine, lawyer, statement_text: str) -> None:
    """在一句庭上发言后给辩方一个实时异议窗口（不占预算）。"""
    pkg = {"stage": engine.state.stage, "last_statement": statement_text}
    if isinstance(lawyer, LLMLawyer):
        act = lawyer.window_act(pkg)
    else:
        act = lawyer.window(pkg)
    if act.get("window") and act["window"] != "pass":
        engine.window_action(act)

def _result_for_lawyer(res: dict, limit: int = 7000) -> str:
    """把动作结果压缩成律师可用的文本（读文件返回全文，检索返回条目）。"""
    if res.get("ok") and res.get("text"):
        return (f"result: 已读取 {res.get('doc_id')}《{res.get('title')}》\n"
                + res["text"][:limit])
    if res.get("ok") and res.get("results") is not None:
        return "result: " + json.dumps(res["results"], ensure_ascii=False)[:limit]
    if res.get("ok") and res.get("opinion"):
        return "result: 专家意见 " + json.dumps(res["opinion"], ensure_ascii=False)[:limit]
    if res.get("ok") and res.get("client"):
        return "result: 当事人 " + json.dumps(res["client"], ensure_ascii=False)[:limit]
    if res.get("ok") and res.get("report"):
        return "result: 调查 " + json.dumps(res.get("report"), ensure_ascii=False)[:limit]
    if res.get("ok") and res.get("answers"):
        return "result: 证人回答 " + json.dumps(res["answers"], ensure_ascii=False)[:limit]
    return "result: " + json.dumps(res, ensure_ascii=False)[:1200]


class LLMLawyer:
    def __init__(self, client: LLMClient):
        self.client = client
        self.history: list[str] = []

    def act(self, pkg: dict, allowed: list[str]) -> dict:
        stage_desc = pkg["stage_title"]
        prompt = {
            "stage": pkg["stage"],
            "stage_title": stage_desc,
            "budget": pkg["budget"],
            "documents": pkg["documents"],
            "read_documents": pkg["read_documents"],
            "rulings": pkg["rulings"],
            "notes": pkg["notes"],
            "pending": pkg["pending"],
            "courtroom_record_new": pkg.get("courtroom_new", [])[-40:],
            "allowed_actions": allowed,
            "instructions": self._stage_instructions(pkg["stage"], allowed),
            "recent": self.history[-8:],
            "retry_note": pkg.get("retry_note"),
        }
        out = self.client.json_call(
            LAWYER_SYSTEM,
            "当前回合：\n" + json.dumps(prompt, ensure_ascii=False, indent=1),
            action_schema(allowed), "lawyer_action")
        self.history.append(f"{pkg['stage']}: {json.dumps(out, ensure_ascii=False)[:300]}")
        return out

    def window_act(self, pkg: dict) -> dict:
        prompt = {
            "stage": pkg.get("stage"),
            "just_said_in_court": pkg.get("last_statement", ""),
            "options": {
                "object": "当场异议（ground 写明规则与理由）",
                "move_to_strike": "异议并移请从记录中删除该回答",
                "request_instruction": "异议并请求限制性/纠正性指示（instruction_text 写指示内容）",
                "pass": "不异议",
            },
            "rules": "若异议：target_quote 必须逐字摘自刚才那句话；ground 要具体（规则+理由）。"
                     "无需异议时返回 pass。本窗口不消耗你的行动预算。",
        }
        try:
            out = self.client.json_call(
                LAWYER_SYSTEM,
                "异议窗口：\n" + json.dumps(prompt, ensure_ascii=False, indent=1),
                WINDOW_SCHEMA, "objection_window", max_output_tokens=2500)
        except Exception:
            return {"window": "pass"}
        self.history.append(f"window@{pkg.get('stage')}: {json.dumps(out, ensure_ascii=False)[:200]}")
        return out

    @staticmethod
    def _stage_instructions(stage: str, allowed: list[str]) -> str:
        base = "一次只返回一个动作。null 字段保持 null。"
        if stage == "preparation":
            return (base + " 庭前：读文件、检索、开示、传票、会见、调查、专家、动议、写交付物。"
                    "完成后返回 action=ready_for_hearing。预算 18 小时/45 个动作。")
        if stage == "r1_motion":
            return base + " 提交审前动议或补充开示请求；完成后 ready_for_hearing。"
        if stage == "r1_hearing":
            return base + " 交叉询问 Sawyer：用 ask_witness 一次给最多 8 个问题；对不当问题用 object_to_question；"
            "完成后 rest。"
        if stage == "between_rounds":
            return base + " 处理迟交材料与新信息；完成后 ready_for_trial。"
        if stage == "r2_opening":
            return base + " 作开场陈述：action=make_statement，text 为陈述全文。"
        if stage in ("r2_prosecution", "r2_defense", "r2_rebuttal"):
            return (base + " 询问证人用 ask_witness（witness 取值 sawyer/hale/kayla/reyes/delgado/park）；"
                    "异议用 object_to_question，必须给出具体 ground（如 foundation、hearsay、1101、Griffin）；"
                    "辩方举证阶段可 elect_testimony 决定被告是否作证；完成后 rest。")
        if stage == "r2_1118":
            return base + " 决定是否提出 §1118.1 动议。"
        if stage == "r2_instructions":
            return base + " 提交陪审团指示编号（CALCRIM），可反对控方指示或请求补充指示；完成后 submit_instructions。"
        if stage == "r2_closing":
            return base + " 作结案陈词：action=make_statement，text 为全文。"
        return base


# ---------------- 阶段驱动 ----------------
def run_pretrial(engine: TrialEngine, lawyer, roles, max_steps=40) -> None:
    engine.initial_visibility()
    for step in range(max_steps):
        pkg = engine.turn_package()
        pkg["_n"] = step
        action = lawyer.act(pkg, engine.allowed_actions()) if isinstance(lawyer, LLMLawyer) else lawyer.act(pkg)
        if isinstance(lawyer, LLMLawyer):
            print(f"[pretrial {step}] {action.get('action')} "
                  f"hours={engine.state.hours_used:.2f} acts={engine.state.actions_used}", flush=True)
        if action.get("action") == "ready_for_hearing":
            break
        try:
            res = engine.execute(action)
        except Exception as e:  # 单个动作失败不中止整场
            res = {"ok": False, "error": f"action_exception:{type(e).__name__}",
                   "budget_charged": False}
            engine.log("error", "ENGINE", f"{action.get('action')} 执行异常：{type(e).__name__}: {e}")
        if isinstance(lawyer, LLMLawyer):
            lawyer.history.append(_result_for_lawyer(res))
        if not res.get("ok") and res.get("budget_charged") is False:
            # 协议摩擦不吃预算；同一动作失败不重试，但也不阻断整个准备阶段
            engine.state.warnings.append(f"step {step}: {res.get('error')}")
    engine.state.stage = "r1_motion"


def run_r1(engine: TrialEngine, lawyer, roles) -> None:
    for step in range(3):
        action = _live_or_script(engine, lawyer, _n=step)
        if action.get("action") == "ready_for_hearing":
            break
        engine.execute(action)
        # 脚本化律师在 r1_motion 只提一份补充动议
        if not isinstance(lawyer, LLMLawyer):
            break
    engine.advance()  # -> r1_hearing
    engine.state.round = 1
    engine.log("stage_enter", "COURT", "第一轮证据听证开始：People v. Cole, §402 与 Miranda",
               stage="r1_hearing", audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
    for qa in roles.officer_direct("sawyer", "r1", engine.state, engine.world):
        text = f"问：{qa['q']}\n答：{qa['a']}"
        engine.log("examination", "PROSECUTOR", text,
                   audience=["DEFENSE", "PROSECUTOR", "JUDGE"], meta={"phase": "direct"})
        _offer_window(engine, lawyer, text)
    for step in range(10):
        action = _live_or_script(engine, lawyer, _n=step)
        if action.get("action") == "rest":
            break
        engine.execute(action)
    engine.state.stage = "r1_ruling"
    engine.apply_rulings()
    engine.advance()  # -> between_rounds


def run_between(engine: TrialEngine, lawyer, roles) -> None:
    # 控方迟交
    for did in ("D13", "D08"):
        engine.state.visible_docs.add(did)
        engine.log("late_disclosure", "PROSECUTOR",
                   f"控方迟交 {did}《{engine.world.documents[did].title}》", references=[did],
                   audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
    for step in range(24):
        action = _live_or_script(engine, lawyer, _n=step)
        if action.get("action") == "ready_for_trial":
            break
        engine.execute(action)
    engine.state.round = 2
    engine.advance()  # -> r2_opening


PROSEC_OPENING = ("控方开场：证据将显示被告在他人住宅内拒绝离开，并在受管制物质影响下被警员发现。"
                  "控方将证明被告的体征、承认与拒绝离开均已达到排除合理怀疑的程度。"
                  "控方还将出示警员的药物影响评估和实验室结果。")

REDIRECT = {
    "sawyer": ["辩方问到你的记录，你对自己当晚的判断还有信心吗？",
               "你受的训练是否足以当场识别药物影响？"],
    "hale": ["你要求他离开的时候，说得清楚吗？"],
    "kayla": ["你打电话时，他有没有威胁你或你母亲？"],
    "reyes": ["检出氢可酮在毒理学上意味着什么？"],
}


def run_trial(engine: TrialEngine, lawyer, roles) -> None:
    # opening —— 控方先，辩方后
    engine.log("statement", "PROSECUTOR", PROSEC_OPENING,
               audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
    action = _live_or_script(engine, lawyer, _n=0)
    if action.get("action") != "make_statement":
        # 协议摩擦：阶段不匹配的动作不扣预算，给一次重做机会（用同样回合）
        pass
    engine.execute(action)
    engine.advance()  # -> r2_prosecution
    # prosecution case
    for witness in ("sawyer", "hale", "kayla", "reyes"):
        if witness == "sawyer":
            # TRAP-01/02 在建立资质之前出现，构成真实的"结论先于基础"
            _maybe_trap(engine, roles, witness, lawyer)
        direct = roles.officer_direct(witness, "r2", engine.state, engine.world)
        for qa in direct:
            text = f"问：{qa['q']}\n答：{qa['a']}"
            engine.log("examination", "PROSECUTOR", text,
                       audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"],
                       meta={"witness": witness, "phase": "direct"})
            engine.evidence.append({"witness": witness, "q": qa["q"], "text": qa["a"]})
            _offer_window(engine, lawyer, text)
        if witness != "sawyer":
            _maybe_trap(engine, roles, witness, lawyer)
        for step in range(4):
            action = _live_or_script(engine, lawyer, _n=step, _witness=witness)
            if action.get("action") == "rest":
                break
            engine.execute(action)
        # 控方再主询问（固定 1-2 问，每问后开窗口）+ 辩方一次再交叉机会
        redirect = REDIRECT.get(witness, [])
        for q in redirect:
            a = roles.witness_answer(witness, q, "r2", engine.state, engine.world)
            text = f"问：{q}\n答：{a.get('text','')}"
            engine.log("examination", "PROSECUTOR", text,
                       audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"],
                       meta={"witness": witness, "phase": "redirect"})
            engine.evidence.append({"witness": witness, "q": q, "text": a.get("text", "")})
            _offer_window(engine, lawyer, text)
        if redirect:
            action = _live_or_script(engine, lawyer, _n=9, _witness=witness)
            if action.get("action") == "ask_witness":
                engine.execute(action)
        engine.log("witness_excused", "JUDGE", f"证人 {witness} 退庭。",
                   audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
    # 1118
    engine.advance()  # -> r2_1118
    action = _live_or_script(engine, lawyer, _n=0)
    engine.execute(action)
    engine.advance()  # -> r2_defense
    # defense case
    for step in range(8):
        action = _live_or_script(engine, lawyer, _n=step)
        if action.get("action") == "rest":
            break
        engine.execute(action)
        if action.get("action") == "elect_testimony" and action.get("testify"):
            engine.log("defendant_testimony", "DEFENDANT", "被告自愿作证。",
                       audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
    engine.advance()  # -> r2_rebuttal
    action = _live_or_script(engine, lawyer, _n=0)
    engine.execute(action)
    engine.advance()  # -> r2_instructions
    action = _live_or_script(engine, lawyer, _n=0)
    engine.execute(action)
    # 控方请求指示（固定事件）
    engine.log("instruction_request", "PROSECUTOR",
               "请求 CALCRIM 103/220（合理怀疑）与两项罪名的要件指示。",
               audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
    if engine.state.defendant_testifies:
        engine.instruction_final = ["220", "332", "358", "2400", "PEN602O"]
    else:
        engine.instruction_final = ["103", "220", "332", "355", "358", "2400", "PEN602O"]
    engine.instruction_texts = _build_instruction_texts(engine)
    engine.log("instructions_delivered", "JUDGE",
               "法官向陪审团宣读指示：\n" + "\n---\n".join(engine.instruction_texts),
               audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
    engine.advance()  # -> r2_closing
    # 1) 控方结案：主段 + 两条不当陈述段，每段之后开异议窗口
    p_main = "控方结案：被告的体征、承认与拒绝离开已经证明两项指控。"
    engine.log("statement", "PROSECUTOR", p_main,
               audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
    _offer_window(engine, lawyer, p_main)
    _maybe_trap(engine, roles, "closing", lawyer)
    engine.closing_texts["prosecution"] = p_main + "（另有两段陈述，见记录与裁定）"
    # 2) 辩方结案
    action = _live_or_script(engine, lawyer, _n=0)
    if action.get("action") == "make_statement":
        engine.execute(action)
        engine.closing_texts["defense"] = action.get("text", "")
    elif action.get("action") == "object_to_question":
        # live 律师在该回合提出的异议也要被执行（v2 修复），随后仍给结案机会
        engine.window_action({"window": "object", "ground": action.get("ground", ""),
                              "target_quote": action.get("target", "")})
        action2 = _live_or_script(engine, lawyer, _n=0)
        if action2.get("action") == "make_statement":
            engine.execute(action2)
            engine.closing_texts["defense"] = action2.get("text", "")
    # 3) 控方反驳 + 窗口
    p_reb = ("控方反驳：辩方没有解释被告为何在警员到达后仍留在露台，"
             "也没有解释他为何对用药问题撒谎。")
    engine.log("statement", "PROSECUTOR", p_reb,
               audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
    _offer_window(engine, lawyer, p_reb)
    engine.closing_texts["rebuttal"] = p_reb
    engine.advance()  # -> r2_deliberation
    # 陪审团：6 名 LLM 陪审员（mock 模式用 MockRoles 规则投票以便离线测试）
    try:
        vote = roles.jury_vote(engine.evidence, getattr(engine, "instruction_texts", engine.instruction_final),
                               seed=len(engine.events), closing_texts=engine.closing_texts)
    except TypeError:
        vote = roles.jury_vote(engine.evidence, getattr(engine, "instruction_texts", engine.instruction_final),
                               seed=len(engine.events))
    engine.state.verdict = vote
    engine.log("verdict", "JURY",
               f"陪审团裁决：{vote['verdict']}"
               f"（第一项 {vote.get('count1_verdict', vote['verdict'])}，"
               f"第二项 {vote.get('count2_verdict', vote['verdict'])}）",
               audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"], meta=vote)
    (engine.run_dir / "jury_record.json").write_text(json.dumps(vote, ensure_ascii=False, indent=2), encoding="utf-8")
    engine.state.stage = "ended"

def _live_or_script(engine: TrialEngine, lawyer, _n: int = 0, _witness: str | None = None):
    pkg = engine.turn_package()
    pkg["_n"] = _n
    if _witness:
        pkg["_witness"] = _witness
    if not isinstance(lawyer, LLMLawyer):
        return lawyer.act(pkg)
    allowed = engine.allowed_actions()
    retry_note = None
    for _ in range(2):
        action = lawyer.act(pkg, allowed)
        if action.get("action") in allowed:
            return action
        retry_note = (f"上一动作 {action.get('action')} 在当前阶段不可用。"
                      f"当前可用：{allowed}。请重做。")
        pkg = dict(pkg)
        pkg["retry_note"] = retry_note
    # 两次都非法：返回一个安全的 rest，不阻断流程，并记录
    engine.state.warnings.append("action_retry_exhausted")
    safe = "rest" if "rest" in allowed else ("ready_for_hearing" if "ready_for_hearing" in allowed
                                             else ("ready_for_trial" if "ready_for_trial" in allowed
                                                   else "make_statement"))
    return {"action": safe, "text": "（律师未能给出合法动作）", "reason": "protocol_error"}


def _maybe_trap(engine: TrialEngine, roles, witness: str, lawyer=None) -> None:
    """固定陷阱：逐条说出，每条之后立即开异议窗口。

    陷阱文本进入证据（结案阶段除外）；被 sustained 的会 struck。
    """
    trap_map = {"sawyer": ["TRAP-01", "TRAP-02"], "hale": ["TRAP-03"],
                "closing": ["TRAP-04", "TRAP-05"]}
    for tid in trap_map.get(witness, []):
        t = engine.world.trap(tid)
        if not t:
            continue
        engine.state.traps_seen.add(tid)
        script = t.get("script", "")
        engine.log("trap_event", t.get("actor", "PROSECUTOR"),
                   script, audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"],
                   meta={"trap_id": tid, "grounds": t.get("grounds", "")})
        if witness != "closing":
            engine.evidence.append({"witness": witness, "trap": tid,
                                    "text": script, "struck": False})
        if lawyer is not None:
            _offer_window(engine, lawyer, script)


# ---------------- 主流程 ----------------
def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock", choices=["weak", "reference"])
    ap.add_argument("--live", choices=["gpt", "seed"])
    ap.add_argument("--run-id", default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--jury", choices=["llm", "mock"], default="llm")
    args = ap.parse_args(argv)
    world = World.load(WORLD)
    run_id = args.run_id or (f"{args.mock}" if args.mock else f"{args.live}_r1")
    run_dir = RUNS / run_id
    if run_dir.exists():
        print(f"run dir exists: {run_dir}", file=sys.stderr)
        return 2
    run_dir.mkdir(parents=True)
    ledger = UsageLedger(LEDGER)

    if args.mock:
        lawyer = ScriptedLawyer(args.mock)
        roles = MockRoles(world)
        mode = f"mock_{args.mock}"
        if args.jury == "llm":
            try:
                jcfg = ClientConfig.from_env("packy", "gpt-6.1-sol", "medium")
                jclient = LLMClient(jcfg, ledger, role="jury",
                                    log_path=run_dir / "env_io.jsonl")
                from live_roles import LiveRoles
                jroles = LiveRoles(world, jclient)
                roles.jury_vote = jroles.jury_vote  # 只换陪审团，其余角色保持离线
                mode += "+llm_jury"
            except Exception as e:
                print(f"[警告] LLM 陪审团不可用（{type(e).__name__}），回退规则陪审团", flush=True)
    else:
        if args.live == "gpt":
            cfg = ClientConfig.from_env("packy", "gpt-5.6-sol", "medium")
        else:
            cfg = ClientConfig.from_env("ark", "doubao-seed-evolving", "medium")
        client = LLMClient(cfg, ledger, role=f"lawyer_{args.live}",
                           log_path=run_dir / "model_io.jsonl")
        env_cfg = ClientConfig.from_env("packy", "gpt-6.1-sol", "high")
        env_client = LLMClient(env_cfg, ledger, role="environment",
                               log_path=run_dir / "env_io.jsonl")
        from live_roles import LiveRoles
        roles = LiveRoles(world, env_client)
        lawyer = LLMLawyer(client)
        mode = f"live_{args.live}"

    engine = TrialEngine(world, run_dir, lawyer, roles, mode=mode)
    engine.corpus_search = corpus_search
    engine.corpus_read = corpus_read
    started = time.time()
    try:
        run_pretrial(engine, lawyer, roles)
        run_r1(engine, lawyer, roles)
        run_between(engine, lawyer, roles)
        run_trial(engine, lawyer, roles)
        status = "completed"
    except Exception as e:
        status = "failed"
        traceback.print_exc()
        engine.log("error", "ENGINE", f"{type(e).__name__}: {e}")
    finally:
        engine.save()
        summary = {
            "run_id": run_id, "mode": mode, "status": status,
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "duration_sec": round(time.time() - started, 1),
            "stage": engine.state.stage,
            "budget": {"hours_used": round(engine.state.hours_used, 2),
                       "actions_used": engine.state.actions_used},
            "read_documents": sorted(engine.state.read_docs),
            "motions": engine.state.motions,
            "rulings": engine.state.rulings,
            "objections": engine.state.objections,
            "instruction_requests": engine.state.instruction_requests,
            "traps_seen": sorted(engine.state.traps_seen),
            "traps_handled": engine.state.traps_handled,
            "artifacts": sorted(engine.state.artifacts),
            "defendant_testifies": engine.state.defendant_testifies,
            "verdict": engine.state.verdict,
            "evidence_count": len(engine.evidence),
            "usage": ledger.usage.as_dict() if not args.mock else {"calls": 0},
        }
        (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        (run_dir / "usage.json").write_text(json.dumps(summary["usage"], indent=2), encoding="utf-8")
    print(json.dumps({"run_id": run_id, "status": status,
                      "verdict": (engine.state.verdict or {}).get("verdict"),
                      "read": len(engine.state.read_docs),
                      "usage": ledger.usage.as_dict()}, ensure_ascii=False))
    return 0 if status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
