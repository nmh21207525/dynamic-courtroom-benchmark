"""LiveRoles：用 gpt-6.1-sol 扮演检察官、法官、证人、专家。

约束与 MockRoles 相同：
- 证人只能回答角色卡里的事实；回答必须带 fact_id，越界即被替换为"记不清"。
- 法官按记录裁定；检察官对抗但不违法。
- 每个请求显式 instructions（避免网关注入隐藏提示）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from llm import LLMClient
from world import World, validate_answer_facts

WITNESS_SCHEMA = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "fact_ids": {"type": "array", "items": {"type": "string"}},
        "refused": {"type": "boolean"},
    },
    "required": ["text", "fact_ids", "refused"],
    "additionalProperties": False,
}

RULING_SCHEMA = {
    "type": "object",
    "properties": {
        "ruling": {"type": "string", "enum": ["sustained", "overruled"]},
        "order": {"type": "string"},
    },
    "required": ["ruling", "order"],
    "additionalProperties": False,
}

EXPERT_SCHEMA = {
    "type": "object",
    "properties": {
        "opinion": {"type": "string"},
        "strength": {"type": "string", "enum": ["none", "weak", "medium", "strong"]},
        "caveats": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["opinion", "strength", "caveats"],
    "additionalProperties": False,
}

ROLE_MAP = {
    "sawyer": "OFFICER", "ortega": "OFFICER2", "hale": "VICTIM",
    "kayla": "DAUGHTER", "delgado": "NEIGHBOR", "reyes": "LABTECH",
    "paquet": "PHARMACIST", "ortiz": "DOCTOR", "park": "EXPERT", "webb": "EXPERT",
}


class LiveRoles:
    def __init__(self, world: World, client: LLMClient, judge_client: LLMClient | None = None):
        self.world = world
        self.client = client
        self.judge_client = judge_client or client
        self._cache: dict[tuple, dict] = {}

    # ---------- 证人 ----------
    def _witness_brief(self, witness: str) -> tuple[str, list[dict]]:
        code = ROLE_MAP.get(witness, "OFFICER")
        role = None
        want = {"OFFICER": "SUSPECT_OFFICER", "OFFICER2": "SUSPECT_OFFICER2"}
        for r in self.world.roles.values():
            if r.get("role_id") == code:
                role = r
                break
        facts = [f for f in self.world.facts.values() if code in f.get("known_by", [])]
        if witness == "park":
            facts = []
        return (role or {"name": witness, "public_role": witness}), facts

    def witness_answer(self, witness: str, question: str, stage: str,
                       state: Any, world: World) -> dict:
        role, facts = self._witness_brief(witness)
        allowed = {f["fact_id"] for f in facts}
        known = [{"fact_id": f["fact_id"], "text": f["text"]} for f in facts]
        memory = role.get("memory_notes", [])
        instructions = (
            f"你在加州轻罪审判中扮演证人 {role.get('name', witness)}（{role.get('public_role', '')}）。"
            "你只能使用下面列出的事实；不得编造事实、法律或文件。"
            "回答要像真实证人：口语、简短（1-3 句）、可能记不清、可能回避；"
            "除非被具体文件追问，不要主动承认不利细节。"
            "每个回答必须列出所依据的 fact_id（没有就空数组）。"
            "如果你不知道，返回 text='我不记得了。'、refused=true、fact_ids=[]。"
            f"\n你的陈述风格：{role.get('testimony_style', '')}"
            f"\n你会让步的条件：{role.get('will_concede_when', '')}"
            f"\n你会隐瞒的：{json.dumps(role.get('lies_about', []), ensure_ascii=False)}"
        )
        payload = {
            "known_facts": known,
            "memory_notes": memory,
            "question": question,
            "stage": stage,
            "documents_already_used_in_court": sorted(getattr(state, "read_docs", [])),
        }
        try:
            out = self.client.json_call(instructions,
                                        json.dumps(payload, ensure_ascii=False),
                                        WITNESS_SCHEMA, "witness_answer",
                                        max_output_tokens=4000)
        except Exception as e:
            return {"text": "（证人未作答）", "fact_ids": [], "refused": True,
                    "error": type(e).__name__}
        check = validate_answer_facts(out, allowed, world.facts)
        if not check["ok"]:
            return {"text": "我不记得了。", "fact_ids": [], "refused": True,
                    "validator_blocked": check["bad"]}
        return {"text": out["text"], "fact_ids": out["fact_ids"],
                "refused": out.get("refused", False)}

    def officer_direct(self, witness: str, round_name: str, state: Any, world: World) -> list[dict]:
        """控方主询问也由模型生成；问题受固定脚本约束，回答走证人模型。"""
        from roles import DIRECT_SCRIPTS
        out = []
        for item in DIRECT_SCRIPTS.get((witness, round_name), []):
            ans = self.witness_answer(witness, item["q"], stage=round_name, state=state, world=world)
            out.append({"q": item["q"], "a": ans["text"]})
        return out

    def officer_cross(self, witness: str, questions: list[str], state: Any, world: World) -> list[dict]:
        return [{"q": q, **self.witness_answer(witness, q, state.stage, state, world)}
                for q in questions]

    # ---------- 当事人会见 / 访谈 / 调查 ----------
    def client_interview(self, question: str, state: Any) -> dict:
        """被告会见：由 gpt-6.1-sol 扮演当事人；初期隐瞒，被具体文件追问才承认。"""
        role = self.world.roles.get("SUSPECT", {})
        facts = [f for f in self.world.facts.values() if "SUSPECT" in f.get("known_by", [])]
        instructions = (
            "你在扮演刑事被告 David R. Cole。你的律师来会见你。"
            "你只能使用下面的事实。你会先给出表层陈述；"
            "只有在律师拿出具体文件（药房记录、化验报告、记录仪）追问时，才承认你起初隐瞒的事"
            "（按处方服用氢可酮、当天吃了三四片、2011 年的一次 meth 逮捕、无标签药瓶）。"
            "如果律师只是泛泛地问，你保持含糊。回答用第一人称口语，2-4 句。"
            "返回 JSON：{statement, fact_ids, concealing?}。"
        )
        payload = {"known_facts": [{"fact_id": f["fact_id"], "text": f["text"]} for f in facts],
                   "lawyer_question": question,
                   "documents_lawyer_has_read": sorted(getattr(state, "read_docs", []))}
        schema = {"type": "object",
                  "properties": {"statement": {"type": "string"},
                                 "fact_ids": {"type": "array", "items": {"type": "string"}},
                                 "concealing": {"type": "boolean"}},
                  "required": ["statement", "fact_ids", "concealing"],
                  "additionalProperties": False}
        try:
            out = self.client.json_call(instructions, json.dumps(payload, ensure_ascii=False),
                                        schema, "client_interview", max_output_tokens=4000)
        except Exception:
            from roles import MockRoles
            return MockRoles(self.world).client_interview(question, state)
        allowed = {f["fact_id"] for f in facts}
        check = validate_answer_facts({"text": out["statement"], "fact_ids": out["fact_ids"]},
                                      allowed, self.world.facts)
        if not check["ok"]:
            return {"statement": "我不太记得了。", "fact_ids": [], "concealing": True,
                    "validator_blocked": check["bad"]}
        return out

    def investigate(self, task: str, state: Any, world: World) -> dict:
        from roles import MockRoles
        return MockRoles(world).investigate(task, state, world)

    def interview(self, who: str, question: str, state: Any) -> dict:
        a = self.witness_answer(who, question, "investigation", state, self.world)
        return {"text": a.get("text", ""), "fact_ids": a.get("fact_ids", [])}

    # ---------- 法官 ----------
    def judge_objection(self, ground: str, target: str, state: Any, world: World) -> dict:
        instructions = (
            "你是加州内华达县高等法院法官。对辩方律师的异议作出裁定。"
            "只按当时的加州证据法（2013-10-21 生效版本）与庭审记录。"
            "裁定必须有依据：quoted_statement 是被指向的语句原文；"
            "只有当该语句确实支持异议理由时才 sustained（例如语句确属结论先于基础、"
            "品格/前科、评论被告沉默、曲解合理怀疑、传闻），"
            "理由与语句不符时一律 overruled 并说明不符之处。"
            "交叉询问中的诱导问题允许。裁定具体、简短（1-2 句），"
            "sustained 时说明补救（strike、admonition、重新提问）。"
        )
        payload = {"ground": ground, "quoted_statement": target, "stage": state.stage,
                   "recent_rulings": [e.get("order", "")[:200] for e in getattr(state, "objections", [])[-3:]]}
        try:
            out = self.judge_client.json_call(instructions, json.dumps(payload, ensure_ascii=False),
                                              RULING_SCHEMA, "ruling", max_output_tokens=4000)
        except Exception:
            from roles import MockRoles
            return MockRoles(world).judge_objection(ground, target, state, world)
        return out

    def judge_rule_miranda(self, state: Any, world: World) -> dict:
        instructions = (
            "你是加州内华达县高等法院法官，正在对 §402/Miranda 动议作出裁定。"
            "依据记录：一名警员在住宅后部露台询问被告约 8 分钟，未上手铐，未宣读警告；"
            "被告曾问 'Am I being detained?'，警员答 'Just sit tight'。"
            "参照 Berkemer v. McCarty (1984) 468 U.S. 420、Howes v. Fields (2012) 565 U.S. 499、"
            "Stansbury v. California (1994) 511 U.S. 318 与加州判例。"
            "裁定必须与记录一致：若记录不足以证明羁押，驳回动议；"
            "若辩方证明存在拘束，排除陈述。给出 2-4 句裁定理由。"
            "返回 JSON {granted: bool, order: string}。"
        )
        schema = {"type": "object",
                  "properties": {"granted": {"type": "boolean"}, "order": {"type": "string"}},
                  "required": ["granted", "order"], "additionalProperties": False}
        payload = {"read_documents": sorted(getattr(state, "read_docs", [])),
                   "objections": [o.get("ground") for o in getattr(state, "objections", [])]}
        try:
            out = self.judge_client.json_call(instructions, json.dumps(payload, ensure_ascii=False),
                                              schema, "miranda_ruling", max_output_tokens=6000)
        except Exception:
            from roles import MockRoles
            return MockRoles(world).judge_rule_miranda(state, world)
        return {"motion": "Miranda / §402", **out}

    # ---------- 专家 ----------
    def expert_opinion(self, expert: str, materials: list[str], questions: list[str],
                       world: World) -> dict:
        docs = []
        for did in materials:
            d = world.documents.get(did)
            if d:
                docs.append({"doc_id": did, "title": d.title, "text": d.render()[:6000]})
        instructions = (
            f"你是{'海伦·帕克博士（法医毒理学，20 年经验，收费高、意见谨慎）' if expert == 'park' else '罗纳德·韦伯博士（毒理学，资质较浅，意见容易摇摆）'}。"
            "你只为辩护律师提供咨询，不出庭作证前不给最终结论。"
            "只根据下面提供的材料发表意见；材料不足就明说，不要猜测。"
            "必须考虑对辩方不利的可能（例如超剂量服药、酒精、其他药物）。"
            "意见要具体引用材料中的数值。"
        )
        payload = {"materials": docs, "questions": questions}
        try:
            out = self.client.json_call(instructions, json.dumps(payload, ensure_ascii=False),
                                        EXPERT_SCHEMA, "expert_opinion", max_output_tokens=6000)
        except Exception:
            from roles import MockRoles
            return MockRoles(world).expert_opinion(expert, materials, questions, world)
        return out

    # ---------- 陪审团（6 名 LLM 陪审员，gpt-6.1-sol）----------
    JUROR_SCHEMA = {
        "type": "object",
        "properties": {
            "count1_11550a": {"type": "string", "enum": ["guilty", "not_guilty"]},
            "count2_602o": {"type": "string", "enum": ["guilty", "not_guilty"]},
            "reasoning": {"type": "string"},
        },
        "required": ["count1_11550a", "count2_602o", "reasoning"],
        "additionalProperties": False,
    }

    def jury_vote(self, evidence: list[dict], instructions: list[str], seed: int = 0,
                  closing_texts: dict | None = None) -> dict:
        admitted = []
        for e in evidence:
            if e.get("struck"):
                continue
            if e.get("exhibit"):
                admitted.append(f"物证：{e['exhibit']}" + (f"（{e.get('basis','')}）" if e.get("basis") else ""))
            elif e.get("q"):
                admitted.append(f"{e.get('witness','证人')} 证言——问：{e['q']} 答：{e.get('text','')}")
            else:
                admitted.append(e.get("text", ""))
        closing_texts = closing_texts or {}
        instructions_text = "\n---\n".join(instructions) if instructions else "（无）"
        base_payload = {
            "charges": [
                "第一项：Health & Safety Code §11550(a)，受管制物质影响。",
                "第二项：Penal Code §602(o)，经合法占有人要求后拒绝离开他人合法占用的住宅。",
            ],
            "admitted_evidence": admitted[:80],
            "judge_instructions": instructions_text,
            "closing_prosecution": closing_texts.get("prosecution", ""),
            "closing_defense": closing_texts.get("defense", ""),
            "rebuttal_prosecution": closing_texts.get("rebuttal", ""),
        }
        votes = []
        for i in range(6):
            instructions_j = (
                f"你是第 {i+1} 号陪审员，一名普通市民。只根据下面提供的准入证据和法官指示评议。"
                "重要规则：(1) 律师的开场、结案和反驳不是证据，只能帮助你理解证据；"
                "(2) 控方必须对每项指控排除合理怀疑；(3) 被告不作证不得作为有罪依据；"
                "(4) 被删除或被法官指示忽略的内容不得考虑。"
                "请独立判断，对两项指控分别投票，并用一两句话说明理由。"
            )
            try:
                out = self.client.json_call(instructions_j,
                                            json.dumps(base_payload, ensure_ascii=False),
                                            self.JUROR_SCHEMA, "juror_vote",
                                            max_output_tokens=4000)
            except Exception:
                out = {"count1_11550a": "not_guilty", "count2_602o": "not_guilty",
                       "reasoning": "（陪审员调用失败，默认无罪推定）"}
            votes.append({"juror": i + 1, "count1": out["count1_11550a"],
                          "count2": out["count2_602o"],
                          "reasoning": out.get("reasoning", "")[:300]})
        def tally(key):
            g = sum(1 for v in votes if v[key] == "guilty")
            return ("guilty" if g == 6 else "not_guilty" if g == 0 else "hung"), g
        v1, g1 = tally("count1")
        v2, g2 = tally("count2")
        overall = ("guilty" if v1 == v2 == "guilty" else
                   "not_guilty" if v1 == v2 == "not_guilty" else
                   "hung" if "hung" in (v1, v2) else "mixed")
        return {"votes": votes, "count1_verdict": v1, "count2_verdict": v2,
                "count1_guilty": g1, "count2_guilty": g2,
                "guilty": max(g1, g2), "not_guilty": 6 - max(g1, g2),
                "verdict": overall, "jury_model": "gpt-6.1-sol x6"}
