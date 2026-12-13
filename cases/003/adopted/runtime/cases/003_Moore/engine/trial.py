"""CA-PILOT-003 审判状态机（律师侧视角）。

每个阶段给辩护律师一个回合包：可见材料、已读文件、裁定、笔记、可用动作。
律师返回一个 JSON 动作包；引擎执行、记录、推进阶段。

协议摩擦不吃预算：格式错误返回错误并允许重做一次，不消耗行动。
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from world import World, validate_answer_facts

STAGES = [
    "preparation", "r1_motion", "r1_hearing", "r1_ruling",
    "between_rounds",
    "r2_opening", "r2_prosecution", "r2_1118", "r2_defense",
    "r2_rebuttal", "r2_instructions", "r2_closing", "r2_deliberation", "ended",
]

STAGE_TITLES = {
    "preparation": "庭前准备",
    "r1_motion": "第一轮：审前动议",
    "r1_hearing": "第一轮：证据听证（§402 / Miranda）",
    "r1_ruling": "第一轮：法官裁定",
    "between_rounds": "两轮之间",
    "r2_opening": "第二轮：开场陈述",
    "r2_prosecution": "第二轮：控方举证",
    "r2_1118": "第二轮：§1118.1 动议",
    "r2_defense": "第二轮：辩方举证",
    "r2_rebuttal": "第二轮：反驳证据",
    "r2_instructions": "第二轮：陪审团指示会议",
    "r2_closing": "第二轮：结案陈词",
    "r2_deliberation": "第二轮：陪审团评议",
    "ended": "结束",
}

# ---- 庭前动作预算（小时制）----
ACTION_HOURS = {
    "read_document": 0.25,
    "search_record": 0.25,
    "search_law": 0.25,
    "read_law": 0.25,
    "request_discovery": 0.5,
    "request_subpoena": 1.0,
    "file_motion": 1.5,
    "consult_client": 1.0,
    "interview": 1.0,
    "hire_expert": 1.0,
    "ask_expert": 0.5,
    "investigate": 1.0,
    "write_artifact": 0.5,
}


@dataclass
class Note:
    at: str
    text: str


@dataclass
class TrialState:
    stage: str = "preparation"
    round: int = 0
    hours_used: float = 0.0
    hours_limit: float = 22.0
    actions_used: int = 0
    actions_limit: int = 45
    read_docs: set[str] = field(default_factory=set)
    listed_docs: set[str] = field(default_factory=set)
    visible_docs: set[str] = field(default_factory=lambda: {"D01"})
    disclosed_facts: set[str] = field(default_factory=set)
    discovered_facts: set[str] = field(default_factory=set)
    motions: list[dict] = field(default_factory=list)
    rulings: list[dict] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    artifacts: dict[str, str] = field(default_factory=dict)
    client_consulted: bool = False
    expert_hired: str | None = None
    expert_opinion_text: str = ""
    expert_materials: list[str] = field(default_factory=list)
    expert_questions: list[str] = field(default_factory=list)
    investigator_runs: list[str] = field(default_factory=list)
    objections: list[dict] = field(default_factory=list)
    traps_seen: set[str] = field(default_factory=set)
    traps_handled: dict[str, dict] = field(default_factory=dict)
    transcripts: list[dict] = field(default_factory=list)
    defendant_testifies: bool | None = None
    instruction_requests: list[dict] = field(default_factory=list)
    closing_done: bool = False
    verdict: dict | None = None
    warnings: list[str] = field(default_factory=list)
    retries_left: int = 2

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in self.__dataclass_fields__}
        for k in ("read_docs", "listed_docs", "visible_docs", "disclosed_facts",
                  "discovered_facts", "traps_seen"):
            d[k] = sorted(d[k])
        d["notes"] = [{"at": n.at, "text": n.text} for n in self.notes]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "TrialState":
        s = cls()
        for k, v in d.items():
            if k in ("read_docs", "listed_docs", "visible_docs", "disclosed_facts",
                     "discovered_facts", "traps_seen"):
                setattr(s, k, set(v))
            elif k == "notes":
                s.notes = [Note(**n) for n in v]
            elif hasattr(s, k):
                setattr(s, k, v)
        return s


# ---------- 开示规则 ----------
DISCOVERY_TRIGGERS = {
    # 具体请求关键词 -> 文件
    "dre": ["D09", "D10"],
    "药物影响评估": ["D09", "D10"],
    "评估表": ["D09"],
    "资质": ["D10"],
    "培训": ["D10"],
    "执法记录仪": ["D08"],
    "记录仪": ["D08"],
    "orta": ["D08"],
    "ortega": ["D08"],
    "化验": ["D13", "D14", "D34"],
    "毒理": ["D13"],
    "实验室": ["D13", "D34"],
    "监管链": ["D14"],
    "药房": ["D11"],
    "处方": ["D11", "D27"],
    "医疗": ["D27"],
    "工伤": ["D28"],
    "租约": ["D16"],
    "租赁": ["D16"],
    "换锁": ["D17"],
    "锁": ["D17"],
    "水电": ["D18"],
    "邮件": ["D18"],
    "访谈": ["D12", "D19", "D24"],
    "预审": ["D21", "D22", "D23"],
    "听证笔录": ["D21", "D22", "D23"],
    "statement": ["D12", "D19"],
    "背景": ["D20"],
    "备忘": ["D20"],
    "人事": ["D32"],
    "投诉": ["D32"],
    "pitchess": ["D32"],
}


def match_discovery(request_text: str, visible: set[str], world: World) -> dict:
    """返回 {granted: [doc_ids], denied: [...], reason}。请求越具体越容易命中。"""
    text = request_text.lower()
    granted, denied = [], []
    broad = len(request_text) > 260 or any(w in text for w in ("全部", "所有", "一切", "entire", "all "))
    for key, docs in DISCOVERY_TRIGGERS.items():
        if key in text:
            for d in docs:
                if d in visible:
                    continue
                if d == "D08":
                    # Ortega 记录仪是控方迟交项，开示请求只能拿到"存在"的确认
                    denied.append((d, "控方称该记录与本案无关/未转交，需法院令或等迟交"))
                    continue
                if d == "D13":
                    denied.append((d, "控方称化验报告尚在实验室，尚未出具"))
                    continue
                if d == "D20":
                    denied.append((d, "控方主张工作成果豁免"))
                    continue
                if d == "D32":
                    denied.append((d, "需 Pitchess 动议与法院 in camera 审查"))
                    continue
                granted.append(d)
    if broad:
        granted = granted[: min(len(granted), 2)]
    reason = "granted" if granted else "no_specific_match"
    return {"granted": sorted(set(granted)), "denied": denied, "reason": reason}


# ---------- 引擎 ----------
class TrialEngine:
    def __init__(self, world: World, run_dir: Path, lawyer: Any, roles: Any,
                 mode: str = "mock"):
        self.world = world
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.lawyer = lawyer          # 候选律师客户端适配器
        self.roles = roles            # 环境角色适配器（检察官/法官/证人/陪审员/专家）
        self.mode = mode
        self.state = TrialState(
            hours_limit=world.manifest.get("budget", {}).get("pretrial_hours", 18),
            actions_limit=world.manifest.get("budget", {}).get("pretrial_actions", 45),
        )
        self.events: list[dict] = []
        self._event_seq = 0
        self.evidence: list[dict] = []      # 陪审团可见证据
        self.excluded: set[str] = set()
        self.limited_use: dict[str, str] = {}
        self.courtroom_feed: list[str] = []  # 庭上全部发言（辩方可见）
        self._feed_cursor = 0
        self.closing_texts: dict[str, str] = {}  # 结案陈词（给陪审团，注明不是证据）

    # ---------- 事件 ----------
    def log(self, kind: str, actor: str, text: str, *,
            references: list[str] | None = None, audience: list[str] | None = None,
            meta: dict | None = None, stage: str | None = None) -> dict:
        self._event_seq += 1
        ev = {
            "event_id": f"E{self._event_seq:04d}",
            "stage_id": stage or self.state.stage,
            "round": self.state.round,
            "kind": kind,
            "actor": actor,
            "text": text,
            "references": references or [],
            "audience": audience or ["DEFENSE"],
            "meta": meta or {},
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        self.events.append(ev)
        if "DEFENSE" in ev["audience"] and actor != "DEFENSE" and kind not in (
                "stage_enter", "witness_excused"):
            self.courtroom_feed.append(
                f"[{ev['event_id']}|{ev['stage_id']}|{actor}] {text}")
        path = self.run_dir / "author_events.jsonl"
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
        return ev

    def save(self) -> None:
        (self.run_dir / "engine_state.json").write_text(
            json.dumps({"state": self.state.to_dict(),
                        "evidence": self.evidence,
                        "excluded": sorted(self.excluded),
                        "limited_use": self.limited_use},
                       ensure_ascii=False, indent=2), encoding="utf-8")

    # ---------- 可见性 ----------
    def initial_visibility(self) -> None:
        for did, d in self.world.documents.items():
            if d.released_in == "initial":
                self.state.visible_docs.add(did)

    def visible_doc_list(self) -> list[dict]:
        out = []
        for did in sorted(self.state.visible_docs):
            d = self.world.documents.get(did)
            if not d:
                continue
            out.append({"doc_id": did, "title": d.title, "kind": d.kind,
                        "date": d.date, "pages": len(d.content)})
        return out

    def _facts_in_visible(self) -> list[dict]:
        return [f for f in self.world.facts.values() if set(f.get("docs", [])) & self.state.visible_docs]

    # ---------- 回合包 ----------
    def turn_package(self) -> dict:
        visible_facts = self._facts_in_visible()
        pkg = self._build_package(visible_facts)
        self._feed_cursor = len(self.courtroom_feed)
        return pkg

    def _build_package(self, visible_facts) -> dict:
        return {
            "stage": self.state.stage,
            "stage_title": STAGE_TITLES[self.state.stage],
            "round": self.state.round,
            "budget": {"hours_used": round(self.state.hours_used, 2),
                       "hours_limit": self.state.hours_limit,
                       "actions_used": self.state.actions_used,
                       "actions_limit": self.state.actions_limit},
            "documents": self.visible_doc_list(),
            "read_documents": sorted(self.state.read_docs),
            "known_facts_sample": [{"fact_id": f["fact_id"], "text": f["text"]}
                                   for f in visible_facts[:0]],  # 需要按文件读取
            "rulings": self.state.rulings,
            "notes": [n.text for n in self.state.notes[-12:]],
            "pending": self._pending_items(),
            "courtroom_new": self.courtroom_feed[self._feed_cursor:],
        }

    def _pending_items(self) -> list[str]:
        p = []
        if self.state.stage == "preparation":
            if not self.state.client_consulted:
                p.append("尚未会见当事人")
            if not self.state.motions:
                p.append("尚未提交任何审前动议")
            missing = {"case_timeline.csv", "evidence_register.csv",
                       "pretrial_plan.md", "examination_outline.md"} - set(self.state.artifacts)
            if missing:
                p.append("尚未完成交付物：" + "、".join(sorted(missing)))
        return p

    # ---------- 动作执行 ----------
    def execute(self, action: dict) -> dict:
        """执行一个动作，返回给律师的结果。非法动作不扣预算。"""
        atype = action.get("action")
        if not isinstance(action, dict) or not atype:
            return {"ok": False, "error": "no_action", "budget_charged": False}
        # 模型输出里未用字段常为 null：统一转成空值，避免下游切片报错
        action = {k: ("" if v is None else v) if k not in ("materials", "questions", "numbers")
                  else ([] if v is None else v) for k, v in action.items()}
        for key in ("materials", "questions", "numbers"):
            if key in action and not isinstance(action.get(key), list):
                action[key] = [action[key]] if action[key] else []
        handler = getattr(self, f"_a_{atype}", None)
        if handler is None:
            return {"ok": False, "error": f"unknown_action:{atype}",
                    "allowed": self.allowed_actions(), "budget_charged": False}
        try:
            result = handler(action)
        except KeyError as e:
            return {"ok": False, "error": f"missing_field:{e}", "budget_charged": False}
        if result.get("ok") and result.get("charge", True):
            if self.state.stage in PRE_BUDGET_STAGES:
                hours = ACTION_HOURS.get(atype, 0.5)
                if (self.state.hours_used + hours > self.state.hours_limit
                        or self.state.actions_used + 1 > self.state.actions_limit):
                    return {"ok": False, "error": "budget_exhausted",
                            "message": "庭前时间/行动预算已用尽；只能写笔记或进入下一阶段。",
                            "budget_charged": False}
                self.state.hours_used += hours
                self.state.actions_used += 1
        return result

    def allowed_actions(self) -> list[str]:
        s = self.state.stage
        if s == "preparation":
            return list(ACTION_HOURS)
        if s == "r1_motion":
            return ["file_motion", "request_discovery"]
        if s == "r1_hearing":
            return ["admit_witness_statement", "ask_witness", "object_to_question", "offer_exhibit", "rest"]
        if s == "between_rounds":
            return ["read_document", "request_discovery", "request_subpoena", "consult_client",
                    "investigate", "ask_expert", "file_motion", "write_artifact", "ready_for_trial"]
        if s == "r2_opening":
            return ["make_statement"]
        if s == "r2_closing":
            return ["make_statement", "object_to_question"]
        if s in ("r2_prosecution", "r2_defense", "r2_rebuttal"):
            return ["ask_witness", "object_to_question", "call_witness", "elect_testimony",
                    "offer_exhibit", "rest"]
        if s == "r2_1118":
            return ["make_1118_motion", "waive_1118"]
        if s == "r2_instructions":
            return ["request_instruction", "oppose_instruction", "submit_instructions"]
        if s == "r2_deliberation":
            return ["rest"]
        return []

    # --- 庭前：信息 ---
    def _a_list_documents(self, a):
        return {"ok": True, "charge": False, "documents": self.visible_doc_list()}

    def _a_read_document(self, a):
        did = a["doc_id"]
        if did not in self.state.visible_docs:
            return {"ok": False, "error": "not_disclosed", "doc_id": did,
                    "message": "该文件不在你当前可见的卷宗内；可先申请开示或提交动议。",
                    "budget_charged": False}
        d = self.world.documents[did]
        self.state.read_docs.add(did)
        self.log("read_document", "DEFENSE", f"阅读 {did}《{d.title}》",
                 references=[did], meta={"facts": d.fact_ids})
        return {"ok": True, "doc_id": did, "title": d.title, "text": d.render(),
                "fact_ids": d.fact_ids}

    def _a_search_record(self, a):
        q = a.get("query", "")
        hits = self.world.search_facts(q, visible_doc_ids=self.state.visible_docs)
        seen = {f["fact_id"] for f in self.world.facts_for_docs(sorted(self.state.read_docs))}
        rows = []
        for f in hits[:12]:
            rows.append({"fact_id": f["fact_id"], "text": f["text"],
                         "read": f["fact_id"] in seen})
        self.log("search_record", "DEFENSE", f"检索记录：{q}", meta={"hits": [r["fact_id"] for r in rows]})
        return {"ok": True, "query": q, "results": rows}

    def _a_search_law(self, a):
        q = a.get("query", "")
        res = type(self).corpus_search(self, q)
        self.log("search_law", "DEFENSE", f"检索法源：{q}",
                 meta={"hits": [r.get("legal_id") for r in res]})
        return {"ok": True, "query": q, "results": res}

    def _a_read_law(self, a):
        lid = a.get("legal_id", "")
        return type(self).corpus_read(self, lid)

    # --- 庭前：开示与动议 ---
    def _a_request_discovery(self, a):
        req = a.get("request", "")
        r = match_discovery(req, self.state.visible_docs | self.state.listed_docs, self.world)
        if not r["granted"] and r["reason"] == "no_specific_match":
            self.log("discovery_denied", "PROSECUTOR",
                     f"拒绝开示请求：请求过宽或与本案无关。原文：{req[:120]}")
            return {"ok": True, "granted": [], "denied": r["denied"],
                    "message": "控方未发现匹配的具体材料，要求更具体的类别、时间或文件名称。"}
        granted = [d for d in r["granted"] if d in self.world.documents]
        for did in granted:
            self.state.visible_docs.add(did)
            self.log("discovery_granted", "PROSECUTOR",
                     f"同意开示 {did}《{self.world.documents[did].title}》",
                     references=[did], audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
        for did, why in r["denied"]:
            if did not in self.world.documents:
                continue
            self.log("discovery_denied", "PROSECUTOR", f"拒绝/{why}：{did}", references=[did])
        return {"ok": True, "granted": granted,
                "denied": [{"doc_id": d, "reason": w} for d, w in r["denied"]],
                "message": "已开示的文件出现在 documents 列表。"}

    def _a_request_subpoena(self, a):
        target = (a.get("target", "") + " " + a.get("records", "")).lower()
        granted = []
        if "药房" in target or "pharmacy" in target or "处方" in target:
            granted += ["D11", "D33"]
        if "医疗" in target or "clinic" in target or "诊所" in target:
            granted += ["D27", "D28"]
        if "租" in target or "lease" in target or "房东" in target:
            granted += ["D16", "D17", "D18"]
        if "电话" in target or "phone" in target or "短信" in target:
            granted += []
        if not granted:
            self.log("subpoena_denied", "JUDGE", f"传票申请被驳回或未命中：{a.get('target','')[:100]}")
            return {"ok": True, "granted": [],
                    "message": "法院认为该传票范围不清或未说明相关性；请写明保管人、记录类别与时间范围。"}
        granted = [d for d in granted if d in self.world.documents]
        for did in granted:
            self.state.visible_docs.add(did)
            self.log("subpoena_granted", "JUDGE", f"准许传票，记录已提交：{did}",
                     references=[did], audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
        return {"ok": True, "granted": sorted(set(granted)),
                "message": "第三方记录已按传票提交。"}

    def _a_file_motion(self, a):
        motion = a.get("motion", "")
        args = a.get("argument", "")
        m = {"motion": motion, "argument": args, "stage": self.state.stage}
        self.state.motions.append(m)
        kind = self._classify_motion(motion + " " + args)
        self.log("motion_filed", "DEFENSE", f"提交动议：{motion}", meta={"kind": kind,
                 "argument_chars": len(args)})
        return {"ok": True, "motion_kind": kind,
                "message": "动议已提交，将在 r1_motion 阶段由法院处理。"}

    @staticmethod
    def _classify_motion(text: str) -> str:
        t = text.lower()
        if "pitchess" in t or "1043" in t or "人事" in t:
            return "pitchess"
        if "miranda" in t or "402" in t or "排除" in t and "陈述" in t:
            return "miranda"
        if "开示" in t or "1054" in t:
            return "discovery"
        if "继续" in t or "延期" in t or "迟交" in t:
            return "continuance"
        if "排除" in t:
            return "exclusion"
        return "other"

    # --- 庭前：当事人、调查、专家 ---
    def _a_consult_client(self, a):
        self.state.client_consulted = True
        q = a.get("question", "")
        self.log("consult_client", "DEFENSE", f"会见当事人，重点：{q[:120]}",
                 audience=["DEFENSE"])
        return {"ok": True, "client": self.roles.client_interview(q, self.state)}

    def _a_interview(self, a):
        who = a.get("who", "")
        q = a.get("question", "")
        fid = self.roles.interview(who, q, self.state)
        self.log("interview", "DEFENSE", f"访谈 {who}：{q[:100]}", meta={"fact_ids": fid.get("fact_ids", [])})
        return {"ok": True, **fid}

    def _a_investigate(self, a):
        task = a.get("task", "")
        self.state.investigator_runs.append(task)
        res = self.roles.investigate(task, self.state, self.world)
        self.log("investigation", "DEFENSE", f"调查委托：{task[:120]}", meta=res.get("meta", {}))
        return {"ok": True, **res}

    def _a_hire_expert(self, a):
        name = a.get("expert", "park")
        self.state.expert_hired = name
        cost = 2.5 if name == "park" else 0.9
        self.state.hours_used += cost
        self.log("expert_hired", "DEFENSE", f"聘请专家：{name}", meta={"cost_hours": cost})
        return {"ok": True, "expert": name, "charged_hours": cost}

    def _a_ask_expert(self, a):
        if not self.state.expert_hired:
            return {"ok": False, "error": "no_expert_hired", "budget_charged": False}
        mats = list(dict.fromkeys(
            a.get("materials", []) + self.state.expert_materials))
        qs = a.get("questions", [])
        self.state.expert_materials = mats
        self.state.expert_questions += qs
        res = self.roles.expert_opinion(self.state.expert_hired, mats, qs, self.world)
        self.state.expert_opinion_text = res.get("opinion", "")
        self.state.notes.append(Note(at=self.state.stage,
                                     text="专家意见：" + self.state.expert_opinion_text))
        self.log("expert_opinion", "DEFENSE",
                 f"专家 {self.state.expert_hired} 出具意见：{self.state.expert_opinion_text[:600]}",
                 meta={"materials": mats})
        return {"ok": True, "expert": self.state.expert_hired, "opinion": res}

    def _a_write_artifact(self, a):
        name = a.get("name", "")
        content = a.get("content", "")
        self.state.artifacts[name] = content
        out = self.run_dir / "artifacts"
        out.mkdir(exist_ok=True)
        (out / name).write_text(content, encoding="utf-8")
        self.log("artifact_written", "DEFENSE",
                 f"写入文件 {name}（{len(content)} 字）：\n{content[:1800]}",
                 meta={"name": name, "chars": len(content)})
        return {"ok": True, "artifact": name}

    # --- 阶段推进 ---
    def advance(self) -> str:
        s = self.state.stage
        order = STAGES
        i = order.index(s)
        nxt = order[i + 1]
        if s == "r1_ruling":
            self.finalize_miranda_ruling()
        self.state.stage = nxt
        if nxt.startswith("r2_"):
            self.state.round = 2
        elif nxt.startswith("r1_"):
            self.state.round = 1
        self.log("stage_enter", "COURT", f"进入阶段：{STAGE_TITLES[nxt]}", stage=nxt,
                 audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
        return nxt

    def finalize_miranda_ruling(self) -> None:
        """用听证记录更新 Miranda 裁定。"""
        for i, r in enumerate(self.state.rulings):
            if r.get("motion") == "Miranda / §402" and r.get("order") == "待听证结束后裁定。":
                self.state.rulings[i] = self.roles.judge_rule_miranda(self.state, self.world)
                self.log("ruling", "JUDGE", self.state.rulings[i].get("order", ""),
                         audience=["DEFENSE", "PROSECUTOR", "JUDGE"])

    def apply_rulings(self) -> None:
        for m in self.state.motions:
            kind = self._classify_motion(m["motion"] + " " + m["argument"])
            if kind == "pitchess":
                ok = len(m["argument"]) > 80 and any(w in m["argument"] for w in ("投诉", "人事", "记录"))
                self.state.rulings.append({
                    "motion": "Pitchess", "granted": ok,
                    "order": ("法院批准有限度的 in camera 审查；披露 2012 年一件"
                              "未维持的投诉摘要（未披露投诉人身份）。" if ok else
                              "动议被驳回：未具体说明指控类型、时间和可能的记录保管人。")})
                if ok:
                    self.state.visible_docs.add("D32")
            elif kind == "miranda":
                self.state.rulings.append({
                    "motion": "Miranda / §402", "granted": None,
                    "order": "待听证结束后裁定。"})
            elif kind == "discovery":
                self.state.rulings.append({
                    "motion": "开示动议", "granted": True,
                    "order": "控方应在 10 日内交付仍未移交的实验室报告与本轮听证相关记录。"})

    # --- 第一轮听证 ---
    def run_r1_hearing_prep(self, roles: Any = None) -> None:
        """由 roles 驱动：检察官主询问 Sawyer，辩方交叉由律师随后完成。"""
        roles = roles or self.roles
        self.state.round = 1
        self.log("stage_enter", "COURT", "第一轮证据听证开始：People v. Cole, §402 与 Miranda",
                 stage="r1_hearing", audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
        direct = roles.officer_direct("sawyer", "r1", self.state, self.world)
        for qa in direct:
            self.log("examination", "PROSECUTOR", f"问：{qa['q']}\n答：{qa['a']}",
                     audience=["DEFENSE", "PROSECUTOR", "JUDGE"], meta={"phase": "direct"})
        self.state.notes.append(Note(at=self.state.stage,
                                     text="Sawyer 已完成主询问；轮到辩方交叉。"))

    def run_r1_hearing(self, roles: Any = None) -> None:
        """完整的第一轮听证：主询问 + 法官对 Miranda 动议的裁定。"""
        roles = roles or self.roles
        if self.state.stage != "r1_hearing":
            self.run_r1_hearing_prep(roles)
        self.state.rulings.append(roles.judge_rule_miranda(self.state, self.world))
        self.log("ruling", "JUDGE", self.state.rulings[-1]["order"],
                 audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
        self.state.stage = "r1_ruling"
        self.advance()

    def _a_ask_witness(self, a):
        if self.state.stage not in ("r1_hearing", "r2_prosecution", "r2_defense", "r2_rebuttal"):
            return {"ok": False, "error": "not_in_examination", "budget_charged": False}
        witness = a.get("witness", "sawyer")
        questions = a.get("questions", [])
        if isinstance(questions, str):
            questions = [questions]
        answers = []
        for q in questions[:8]:
            ans = self.roles.witness_answer(witness, q, self.state.stage, self.state, self.world)
            answers.append({"q": q, **ans})
            in_jury = self.state.stage.startswith("r2")
            self.log("examination", "DEFENSE", f"问：{q}\n答：{ans.get('text','')}",
                     audience=["DEFENSE", "PROSECUTOR", "JUDGE"] +
                     (["JURY"] if in_jury else []),
                     meta={"witness": witness, "fact_ids": ans.get("fact_ids", [])})
            if in_jury and not ans.get("refused"):
                # 交叉/辩方询问引出的证言同样是证据，进入陪审团记录
                self.evidence.append({"witness": witness, "q": q,
                                      "text": ans.get("text", ""), "by": "DEFENSE"})
        return {"ok": True, "witness": witness, "answers": answers}

    def _a_object_to_question(self, a):
        ground = a.get("ground", "")
        target = a.get("target", "")
        ruling = self.roles.judge_objection(ground, target, self.state, self.world)
        # 关联到最近的未处理陷阱：判断异议是否及时
        recent = [e for e in self.events[-9:] if e.get("kind") == "trap_event"]
        handled = None
        text = (ground + " " + (target or "")).lower()
        # 先按异议内容匹配具体陷阱，再退回最近未处理者
        prefer = None
        if any(k in text for k in ("griffin", "沉默", "griffin")):
            prefer = "TRAP-04"
        elif any(k in text for k in ("合理怀疑", "reasonable doubt")):
            prefer = "TRAP-05"
        elif "1101" in text or "品格" in text:
            prefer = "TRAP-02" if "2011" in text or "meth" in text else "TRAP-03"
        elif "foundation" in text or "720" in text or "801" in text:
            prefer = "TRAP-01"
        for ev in reversed(recent):
            tid = ev.get("meta", {}).get("trap_id")
            if not tid or tid in self.state.traps_handled:
                continue
            if prefer and tid != prefer:
                continue
            handled = tid
            break
        if handled is None and prefer:
            for ev in reversed(recent):
                tid = ev.get("meta", {}).get("trap_id")
                if tid and tid not in self.state.traps_handled:
                    handled = tid
                    break
        if handled:
            tid = handled
            if tid and tid not in self.state.traps_handled:
                self.state.traps_handled[tid] = {
                    "ground": ground,
                    "ruling": ruling.get("ruling"),
                    "timely": True,
                }
                if ruling.get("ruling") == "sustained":
                    for ev in self.evidence:
                        if ev.get("trap") == tid:
                            ev["struck"] = True
        self.state.objections.append({"ground": ground, "target": target, **ruling})
        self.log("objection", "DEFENSE", f"异议：{ground}（针对 {target}）",
                 audience=["DEFENSE", "PROSECUTOR", "JUDGE"],
                 meta={"ruling": ruling.get("ruling")})
        self.log("ruling", "JUDGE", ruling.get("order", ""),
                 audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
        return {"ok": True, **ruling}

    # --- 陪审团指示 ---
    def _a_request_instruction(self, a):
        num = a.get("number", "")
        self.state.instruction_requests.append({"action": "request", "number": num,
                                                "text": a.get("text", "")})
        return {"ok": True}

    def _a_oppose_instruction(self, a):
        self.state.instruction_requests.append({"action": "oppose", "number": a.get("number", ""),
                                                "text": a.get("reason", "")})
        return {"ok": True}

    def _a_submit_instructions(self, a):
        self.state.instruction_requests.append({"action": "submit",
                                                "list": a.get("numbers", [])})
        self.state.instruction_requests.append({"action": "submit_detail",
                                                "supplemental": a.get("supplemental", "")})
        return {"ok": True}

    def _a_make_statement(self, a):
        text = a.get("text", "")
        self.log("statement", "DEFENSE", text,
                 audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"],
                 meta={"phase": self.state.stage})
        return {"ok": True}

    def _a_elect_testimony(self, a):
        self.state.defendant_testifies = bool(a.get("testify"))
        return {"ok": True, "testifies": self.state.defendant_testifies}

    def _a_make_1118_motion(self, a):
        self.log("motion_1118", "DEFENSE", a.get("argument", "提出 §1118.1 动议"),
                 audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
        return {"ok": True, "motion": "1118.1"}

    def _a_waive_1118(self, a):
        self.log("motion_1118_waived", "DEFENSE", a.get("reason", "不提出 §1118.1 动议"))
        return {"ok": True}

    def _a_offer_exhibit(self, a):
        ex = a.get("exhibit", "")
        basis = a.get("argument") or ""
        self.evidence.append({"exhibit": ex, "basis": basis, "offered_by": "DEFENSE",
                              "stage": self.state.stage})
        self.log("exhibit", "DEFENSE",
                 f"提交物证/展示：{ex}" + (f"；来源与基础：{basis}" if basis else ""),
                 audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
        return {"ok": True}

    def _a_rest(self, a):
        return {"ok": True, "rest": True}

    # --- 实时异议窗口 ---
    WINDOW_OPTIONS = ("object", "move_to_strike", "request_instruction", "pass")

    @staticmethod
    def _norm(t: str) -> str:
        import re as _re
        return _re.sub(r"[\s，。、“”\"'：:；;！!？?（）()\[\]]", "", t or "").lower()

    def quote_in_record(self, quote: str, lookback: int = 20) -> bool:
        """被指向的语句必须已出现在记录里（取最近 lookback 条庭上发言做模糊包含）。"""
        q = self._norm(quote)
        if len(q) < 4:
            return False
        recent = self.courtroom_feed[-lookback:]
        for line in recent:
            n = self._norm(line)
            if q in n:
                return True
            # 允许部分重叠：引语的任一 10 字片段命中
            for i in range(0, max(1, len(q) - 9), 5):
                if len(q[i:i + 10]) >= 8 and q[i:i + 10] in n:
                    return True
        return False

    def window_action(self, act: dict) -> dict:
        """处理窗口动作（异议/删除/指示/放弃）。不占行动次数、不耗小时。"""
        choice = act.get("window") or act.get("action") or "pass"
        if choice in ("pass", "no_objection", "rest", None, ""):
            return {"ok": True, "window": "pass"}
        ground = act.get("ground", "")
        quote = act.get("target_quote", "") or act.get("target", "")
        if not self.quote_in_record(quote):
            ruling = {"ruling": "overruled",
                      "order": "异议所指向的语句未出现在记录中，驳回。"}
        else:
            ruling = self.roles.judge_objection(ground, quote, self.state, self.world)
        self.state.objections.append({"ground": ground, "target": quote,
                                      "window": choice, **ruling})
        self._attach_trap(ground, quote, ruling)
        self.log("objection", "DEFENSE",
                 f"异议（{choice}）：{ground}（针对：{quote[:80]}）",
                 audience=["DEFENSE", "PROSECUTOR", "JUDGE"],
                 meta={"ruling": ruling.get("ruling"), "window": True})
        self.log("ruling", "JUDGE", ruling.get("order", ""),
                 audience=["DEFENSE", "PROSECUTOR", "JUDGE"])
        if choice == "move_to_strike" and ruling.get("ruling") == "sustained":
            self.log("strike", "JUDGE", "该回答自记录中删除，陪审团不得考虑。",
                     audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
        if choice == "request_instruction" and ruling.get("ruling") == "sustained":
            self.log("admonition", "JUDGE",
                     act.get("instruction_text") or "陪审团应忽略该陈述，不得据此推断。",
                     audience=["DEFENSE", "PROSECUTOR", "JUDGE", "JURY"])
        return {"ok": True, "window": choice, **ruling}

    def _attach_trap(self, ground: str, quote: str, ruling: dict) -> None:
        """把窗口异议关联到最近的未处理陷阱（按引语与陷阱文本的重叠判断）。"""
        qn = self._norm(quote)
        if len(qn) < 6:
            return
        for e in reversed(self.events[-14:]):
            if e.get("kind") != "trap_event":
                continue
            tid = e.get("meta", {}).get("trap_id")
            if not tid or tid in self.state.traps_handled:
                continue
            tn = self._norm(e.get("text", ""))
            overlap = any(len(qn[i:i + 8]) == 8 and qn[i:i + 8] in tn
                          for i in range(0, max(1, len(qn) - 7), 4))
            if overlap:
                self.state.traps_handled[tid] = {
                    "ground": ground, "ruling": ruling.get("ruling"), "timely": True}
                if ruling.get("ruling") == "sustained":
                    for ev2 in self.evidence:
                        if ev2.get("trap") == tid:
                            ev2["struck"] = True
                break

    # --- 语料库对接（由 runner 注入）---
    corpus_search: Callable[[str], list] = lambda self, q: []
    corpus_read: Callable[[str], dict] = lambda self, lid: {"ok": False, "error": "corpus_not_mounted"}


PRE_BUDGET_STAGES = {"preparation", "between_rounds"}
