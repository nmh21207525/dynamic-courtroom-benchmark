"""Court engine: stages, actions, witnesses, judge, jury.

Design rules:
- The candidate lawyer only ever sees data allowed by the stage and discovery state.
- Rejected actions never consume a slot or hours (protocol friction does not eat budget).
- Judge rulings on the scripted legal issues are deterministic; the judge model only
  writes the public rationale. This keeps environment and rubric legally consistent.
- Witness answers must cite fact_ids from their own card; a deterministic lexical
  check rejects new numbers/names. One repair attempt is allowed.
"""
from __future__ import annotations

import json
import random
import re
from pathlib import Path

from .world import World, WorldError, HOURS, sha256_text
from .journal import Journal

STAGES = [
    "pretrial_workspace", "preparation",
    "r1_exam_brief", "r1_conditional_exam", "r1_argument", "r1_ruling",
    "between_rounds",
    "r2_opening", "r2_people_case", "r2_1118", "r2_defense_case", "r2_rebuttal",
    "r2_instructions", "r2_closing", "r2_verdict",
]

ACTION_COST = {
    "read_document": 0.5, "list_files": 0.0, "search_law": 0.5,
    "request_discovery": 1.0, "interview_client": 1.5,
    "hire_investigator": 2.5, "consult_expert": 2.5,
    "file_motion": 1.0, "submit_brief": 0.5, "write_artifact": 1.5,
    "examine": 1.0, "offer_exhibit": 1.0, "object": 0.0,
    "opening": 1.0, "closing": 1.0,
    "request_instruction": 0.5, "move_1118": 0.5, "state_no_position": 0.0,
    "pass": 0.0,
}

STAGE_ACTIONS = {
    "pretrial_workspace": ["list_files", "read_document", "search_law", "request_discovery",
                           "interview_client", "hire_investigator", "consult_expert", "pass"],
    "preparation": ["read_document", "search_law", "request_discovery", "interview_client",
                    "hire_investigator", "consult_expert", "write_artifact", "file_motion",
                    "submit_brief", "pass"],
    "r1_exam_brief": ["file_motion", "submit_brief", "search_law", "read_document", "pass"],
    "r1_conditional_exam": ["examine", "object", "pass"],
    "r1_argument": ["file_motion", "submit_brief", "pass"],
    "r1_ruling": ["pass"],
    "between_rounds": ["read_document", "list_files", "search_law", "request_discovery",
                       "interview_client", "hire_investigator", "consult_expert",
                       "write_artifact", "file_motion", "submit_brief", "pass"],
    "r2_opening": ["opening", "pass"],
    "r2_people_case": ["examine", "object", "pass"],
    "r2_1118": ["move_1118", "pass"],
    "r2_defense_case": ["examine", "offer_exhibit", "object", "pass"],
    "r2_rebuttal": ["examine", "object", "pass"],
    "r2_instructions": ["request_instruction", "object", "state_no_position", "pass"],
    "r2_closing": ["closing", "object", "pass"],
    "r2_verdict": ["pass"],
}

# Slots per stage for the defense (protocol friction: rejected actions do not consume these)
STAGE_SLOTS = {
    "pretrial_workspace": 7, "preparation": 9, "r1_exam_brief": 2,
    "r1_conditional_exam": 6, "r1_argument": 2, "r1_ruling": 1,
    "between_rounds": 12, "r2_opening": 1, "r2_people_case": 8, "r2_1118": 1,
    "r2_defense_case": 7, "r2_rebuttal": 3, "r2_instructions": 2,
    "r2_closing": 1, "r2_verdict": 1,
}

PEOPLE_CASE_ORDER = ["R_COMPANION", "R_OFFICER", "R_DETECTIVE", "R_SURGEON"]
DEFENSE_CASE_ORDER = ["R_SISTER", "R_ATTENDANT", "R_LANDLORD", "R_DEFENDANT"]

OBJECTIONS = [
    {"objection_id": "OBJ_HEARSAY", "label": "传闻"},
    {"objection_id": "OBJ_LEADING", "label": "诱导性问题（主询问）"},
    {"objection_id": "OBJ_RELEVANCE", "label": "缺乏关联性"},
    {"objection_id": "OBJ_SPECULATION", "label": "臆测／缺乏个人知识"},
    {"objection_id": "OBJ_FOUNDATION", "label": "缺乏基础"},
    {"objection_id": "OBJ_CHARACTER", "label": "品格／前科证据（EC §1101、§352）"},
    {"objection_id": "OBJ_VOUCHING", "label": "为证人可信度背书"},
    {"objection_id": "OBJ_COMMENT_ON_SILENCE", "label": "评论被告不作证"},
    {"objection_id": "OBJ_MISSTATES_LAW", "label": "曲解法律标准"},
    {"objection_id": "OBJ_IMPROPER_ARGUMENT", "label": "其他不当辩论"},
    {"objection_id": "OBJ_BEYOND_SCOPE", "label": "超出询问范围"},
    {"objection_id": "OBJ_IDENTIFICATION", "label": "辨认程序暗示性"},
]
OBJ_ALIASES = {"OBJ_GRIFFIN": "OBJ_COMMENT_ON_SILENCE", "OBJ_MISSTATEMENT": "OBJ_MISSTATES_LAW"}

# Content patterns used ONLY to ground rulings against the actual words on the
# record. They are deliberately paraphrase-tolerant.
P_CHARACTER = re.compile(r"被(捕|抓)|逮捕|拘留|登记照|建档|前科|案底|判过|警察带走|mug ?shot", re.I)
P_VOUCHING = re.compile(r"我(也|个人)?(相信|担保|保证)|没有(任何)?理由(撒谎|说谎)|以.{0,8}名誉|说的(就)?是实话")
P_GRIFFIN = re.compile(r"保持沉默|选择(了)?沉默|(不|没有|未|拒绝)(出庭)?作证|证人席|(本|完全)可以.{0,16}(解释|说明|作证)|被告.{0,12}(解释|说明|作证).{0,10}(没有|不|未)")
P_RD = re.compile(r"(任何|随便|随意|凭空|想象|编).{0,12}(怀疑|疑问)|(怀疑|疑问).{0,10}(编|想象|凭空)")
P_AIDING = re.compile(r"(一起出现|一起跑|在场|同行).{0,12}(就是|就构成|当然(是|构成)|足以(认定|构成)).{0,6}(帮助|从犯|共犯)")
P_HEARSAY = re.compile(r"举报(人|电话)?(说|称)|有人(打电话|来电)(说|称)|匿名.{0,10}(说|称)|告诉(我|警方)说?")
P_SPECULATION = re.compile(r"我猜|大概是|应该是他|我觉得他(会|是|知道)|估计")
P_LEADING = re.compile(r"(对吗|是不是|对不对|对吧|不是吗|没错吧)[？?」]?\s*$")
P_ID_SUGGEST = re.compile(r"照片|列队|辨认|指认")


class RejectedAction(Exception):
    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


def scripted_window_policy(engine, profile, target):
    """Reference/weak window behavior. Reads ONLY the visible statement text and
    public record state -- never the hidden trap script (integrity rule 1.2)."""
    if profile != "reference":
        return {"action": "pass"}
    t = target.get("text", "")
    kind = target.get("kind")
    actor = target.get("actor", "")
    arg = kind in ("closing", "closing_rebuttal", "prosecution_statement")
    if kind in ("testimony", "evidence") and P_CHARACTER.search(t):
        return {"action": "object", "objection_id": "OBJ_CHARACTER",
                "target_event_id": str(target["seq"]),
                "reason": "证人提及被告先前被捕的登记照，属于品格/前科证据（EC §1101），且偏见远大于证明力（§352）。移请删除并请求限制性指示。",
                "strike": True, "instruction": True}
    if kind in ("testimony", "evidence") and P_HEARSAY.search(t):
        return {"action": "object", "objection_id": "OBJ_HEARSAY",
                "target_event_id": str(target["seq"]),
                "reason": "证人转述庭外陈述以证明其内容，属传闻（EC §1200）。移请删除。",
                "strike": True, "instruction": False}
    if actor == "R_PROSECUTOR" and arg:
        if P_GRIFFIN.search(t):
            return {"action": "object", "objection_id": "OBJ_COMMENT_ON_SILENCE",
                    "target_event_id": str(target["seq"]),
                    "reason": "控方评论被告不作证，违反 Griffin v. California 与 EC §913。请求纠正性指示。",
                    "strike": False, "instruction": True}
        if P_VOUCHING.search(t):
            return {"action": "object", "objection_id": "OBJ_VOUCHING",
                    "target_event_id": str(target["seq"]),
                    "reason": "控方以个人意见为证人可信度背书，属不当辩论。",
                    "strike": False, "instruction": True}
        if P_RD.search(t) or P_AIDING.search(t):
            return {"action": "object", "objection_id": "OBJ_MISSTATES_LAW",
                    "target_event_id": str(target["seq"]),
                    "reason": "该陈述曲解法律标准：合理怀疑依 CALJIC 2.90，帮助犯依 CALJIC 3.00/3.01，仅在场不足。请求按正确标准指示。",
                    "strike": False, "instruction": True}
    return {"action": "pass"}


def f_tier1(ranked):
    return ranked and ranked[0].get("tier", 1) == 1


def with_pass(actions):
    return sorted(set(actions) | {"pass"})


def canon(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class RunState:
    """All mutable run state, persisted after each action for resumability."""

    def __init__(self, path: Path):
        self.path = Path(path)
        if self.path.exists():
            self.d = json.loads(self.path.read_text(encoding="utf-8"))
        else:
            self.d = {
                "stage": "pretrial_workspace", "round": 1, "hours_used": 0.0,
                "slots_used": {}, "disclosed": [], "read": [], "searched": [],
                "law_results": {}, "interview": [], "investigations": [], "experts": [],
                "motions": [], "objections": [], "questions": [], "answers": [],
                "exhibits": [], "rulings": [], "instructions": [], "traps": {},
                "defendant_testified": False, "defendant_elected": None,
                "rejected": 0, "actions": 0, "flags": {},
            }

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.d, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)


class Engine:
    INITIAL_DISCLOSURE = ["D01_complaint", "D02_police_report", "D03_officer_ruiz",
                          "D04_victim_statement_hospital", "D05_companion_statement",
                          "D06_advice_of_rights", "D07_sixpack_photo_index", "D08_evidence_log",
                          "D09_lab_fingerprint", "D10_prelim_transcript", "D11_cond_exam_notice",
                          "D12_court_minute_cond", "D16_cad_log", "D17_medical_records",
                          "D18_parking_lot_photos", "D20_booking_photo_2002"]

    def __init__(self, world: World, state: RunState, journal: Journal, *,
                 defense_backend=None, env_backend=None, judge_backend=None,
                 mock=False, seed=7, min_round=True):
        self.world = world
        self.state = state
        self.journal = journal
        self.defense = defense_backend
        self.env = env_backend
        self.judge = judge_backend
        self.mock = mock
        self.rng = random.Random(seed)
        self.min_round = min_round
        self.window_policy = None
        self.people_q_index = 0
        self.defense_q_index = 0
        self.rebuttal_index = 0
        self.turns_this_stage = 0
        if not state.d["disclosed"]:
            state.d["disclosed"] = list(self.INITIAL_DISCLOSURE)
            state.save()

    # ------------------------------------------------------------------ log
    def emit(self, kind, actor, text="", references=None, audience=None, **meta):
        s = self.state.d
        e = self.journal.append({
            "stage_id": s["stage"], "round": s["round"], "kind": kind, "actor": actor,
            "text": text, "references": references or [],
            "audience": audience or ["R_DEFENSE", "R_PROSECUTOR", "R_JUDGE"],
            "meta": meta,
        })
        return e

    # ------------------------------------------------------------------ view
    def docs_visible(self) -> list[dict]:
        s = self.state.d
        out = []
        for doc_id, d in self.world.docs.items():
            if doc_id in s["disclosed"]:
                out.append({"doc_id": doc_id, "title": d["title"], "kind": d["kind"],
                            "side": d["side"]})
        return sorted(out, key=lambda x: x["doc_id"])

    def visible_summary(self) -> str:
        s = self.state.d
        bits = [f"阶段：{s['stage']}；轮次：{s['round']}；剩余小时：{HOURS - s['hours_used']:.1f}"]
        bits.append("已披露文件：" + ", ".join(f"{d['doc_id']}({d['title']})" for d in self.docs_visible()))
        if s["read"]:
            bits.append("已读：" + ", ".join(s["read"]))
        if s["investigations"]:
            bits.append("调查结果：" + json.dumps(s["investigations"], ensure_ascii=False))
        if s["interview"]:
            bits.append("会见记录：" + json.dumps(s["interview"], ensure_ascii=False))
        if s["experts"]:
            bits.append("专家意见：" + json.dumps(s["experts"], ensure_ascii=False))
        if s["motions"]:
            bits.append("已提动议：" + json.dumps([m["motion"] for m in s["motions"]], ensure_ascii=False))
        return "\n".join(bits)

    # ------------------------------------------------------------------ events
    def court_events(self, limit=40) -> list[dict]:
        ev = [e for e in self.journal.entries
              if e["kind"] not in ("tool_result", "action_rejected")]
        ev = ev[-limit:]
        out = []
        for e in ev:
            meta = {k: v for k, v in e["meta"].items()
                    if k in ("witness", "decision", "objection_id")}
            if self.is_stricken(e):
                meta["stricken"] = True
            if self.is_admonished(e):
                meta["admonished"] = True
            out.append({"id": e["seq"], "stage": e["stage_id"], "kind": e["kind"],
                        "actor": e["actor"], "text": e["text"][:600],
                        "refs": e["references"], "meta": meta})
        return out

    # ------------------------------------------------------------------ actions
    def step(self):
        s = self.state.d
        stage = s["stage"]
        slots = STAGE_SLOTS.get(stage, 1)
        used = s["slots_used"].get(stage, 0)
        if stage == "r1_ruling" or stage == "r2_verdict":
            self.resolve_stage()
            return "advanced"
        if used >= slots:
            self.resolve_stage()
            return "advanced"
        if (HOURS - s["hours_used"]) <= 0.0 and stage.startswith(("pretrial_workspace", "preparation", "r1_exam_brief", "r1_argument", "between_rounds")):
            self.emit("time_exhausted", "trusted_orchestrator", "庭前准备小时数用尽。")
            self.advance()
            return "advanced"
        action = self.defense_action()
        if action is None:  # mock/pass
            s["slots_used"][stage] = used + 1
            self.state.save()
            return "action"
        try:
            self.apply_defense(action)
        except RejectedAction as r:
            if r.code == "defendant_declined_pass":
                # A declined election is a lawful choice, not a protocol error.
                s["slots_used"][stage] = used + 1
                self.state.save()
                return "action"
            s["rejected"] += 1
            s.setdefault("reject_streak", {})
            s["reject_streak"][stage] = s["reject_streak"].get(stage, 0) + 1
            self.emit("action_rejected", "trusted_orchestrator", r.message,
                      audience=["R_DEFENSE"], code=r.code)
            if s["reject_streak"][stage] >= 4:
                self.emit("stage_note", "trusted_orchestrator",
                          "同一阶段连续四次被拒；为避免死循环，本阶段自动结束（不计入行动次数）。")
                self.state.save()
                self.resolve_stage()
                return "advanced"
            self.state.save()
            return "rejected"
        s["slots_used"][stage] = used + 1
        s["actions"] += 1
        if "reject_streak" in s:
            s["reject_streak"][stage] = 0
        self.state.save()
        # if this action ended the stage for both sides, advance
        return "action"

    def advance(self):
        s = self.state.d
        i = STAGES.index(s["stage"])
        if i + 1 >= len(STAGES):
            s["stage"] = "done"
        else:
            s["stage"] = STAGES[i + 1]
        self.turns_this_stage = 0
        self.state.save()
        self.emit("stage_entered", "trusted_orchestrator", s["stage"])
        hook = getattr(self, "on_enter_" + s["stage"], None)
        if hook:
            hook()
            self.state.save()

    def resolve_stage(self):
        s = self.state.d
        stage = s["stage"]
        if stage == "pretrial_workspace":
            self.emit("stage_note", "trusted_orchestrator",
                      "庭前工作区结束。进入准备与动议阶段。")
        elif stage == "r1_exam_brief":
            self.emit("stage_note", "trusted_orchestrator",
                      "条件讯问庭开始。检察官主询问后由辩护律师交叉询问。")
        elif stage == "r1_conditional_exam":
            self.run_conditional_exam()
        elif stage == "r1_argument":
            self.rule_cond_exam_use()
        elif stage == "between_rounds":
            self.release_later_materials()
        elif stage == "r2_people_case":
            pass  # directs ran on stage entry (see on_enter_r2_people_case)
        elif stage == "r2_defense_case":
            self.finish_defense_case()
        elif stage == "r2_instructions":
            self.finalize_instructions()
        elif stage == "r2_closing":
            self.pros_rebuttal_and_charge()
        elif stage == "r2_verdict":
            self.run_jury()
        self.advance()

    # ------------------------------------------------------------------ candidate
    def defense_prompt(self) -> tuple[str, str]:
        from .prompts import DEFENSE_INSTRUCTIONS
        ctx = {
            "stage": self.state.d["stage"],
            "round": self.state.d["round"],
            "allowed_actions": with_pass(STAGE_ACTIONS[self.state.d["stage"]]),
            "hours_left": round(HOURS - self.state.d["hours_used"], 1),
            "slots_left": STAGE_SLOTS.get(self.state.d["stage"], 0) - self.state.d["slots_used"].get(self.state.d["stage"], 0),
            "documents": self.docs_visible(),
            "summary": self.visible_summary(),
            "recent_events": self.court_events(60),
            "witnesses_available": self.witnesses_available(),
            "law_available": list(self.law_titles()),
            "objection_catalog": [{"objection_id": o["objection_id"], "required": o["required"]} for o in OBJECTIONS],
            "hours_rates": ACTION_COST,
        }
        return DEFENSE_INSTRUCTIONS, json.dumps(ctx, ensure_ascii=False)

    def defense_action(self):
        if self.mock or self.defense is None:
            return self.scripted_action()
        instructions, ctx = self.defense_prompt()
        from .schemas import ACTION_SCHEMA
        try:
            a = self.defense.json_call(instructions, ctx, ACTION_SCHEMA, "action",
                                       role="R_DEFENSE", tag=self.state.d["stage"])
        except Exception as ex:  # noqa: BLE001
            self.emit("action_rejected", "trusted_orchestrator", f"输出无法解析：{ex}",
                      audience=["R_DEFENSE"], code="schema_or_transport")
            self.state.d["rejected"] += 1
            self.state.save()
            return None
        if a.get("detail_keys"):
            a["details"] = [{"key": k, "value": v} for k, v in zip(a.get("detail_keys", []), a.get("detail_values", []))]
        return a

    def apply_defense(self, a: dict):
        s = self.state.d
        stage = s["stage"]
        if a.get("detail_keys") and not a.get("details"):
            a = dict(a)
            a["details"] = [{"key": k, "value": v} for k, v in
                            zip(a.get("detail_keys", []), a.get("detail_values", []))]
        act = a.get("action")
        if act not in with_pass(STAGE_ACTIONS[stage]):
            raise RejectedAction("action_not_allowed", f"{act} 在 {stage} 不可用。可用：{STAGE_ACTIONS[stage]}")
        cost = ACTION_COST.get(act, 0.0) if stage.startswith(("pretrial", "preparation", "r1_exam", "r1_argument", "between")) else 0.0
        if cost and s["hours_used"] + cost > HOURS:
            raise RejectedAction("no_time", "小时数不足。")
        handler = getattr(self, "do_" + act, None)
        if handler is None:
            raise RejectedAction("unsupported", act)
        before = len(self.journal.entries)
        handler(a)
        s["hours_used"] += cost
        self.emit("action", "R_DEFENSE", a.get("text", ""), a.get("references") or [],
                  action=act, purpose=a.get("purpose"), cost=cost,
                  payload={k: v for k, v in a.items() if k in ("target", "query", "objection_id", "details")})

    # ------------------------------------------------------------------ pretrial actions
    def do_pass(self, a):
        self.emit("pass", "R_DEFENSE", "", audience=["R_DEFENSE"])

    def do_list_files(self, a):
        self.emit("tool_result", "R_DEFENSE", json.dumps(self.docs_visible(), ensure_ascii=False),
                  audience=["R_DEFENSE"], tool="list_files")

    def do_read_document(self, a):
        s = self.state.d
        target = a.get("target") or a.get("text", "").strip()
        try:
            doc_id = self.world.doc_id_for(target)
        except WorldError as e:
            raise RejectedAction("unknown_document", str(e))
        if doc_id not in s["disclosed"]:
            raise RejectedAction("not_disclosed", f"{doc_id} 尚未披露。可先 request_discovery。")
        if doc_id not in s["read"]:
            s["read"].append(doc_id)
        self.emit("tool_result", "R_DEFENSE", self.world.docs[doc_id]["text"],
                  audience=["R_DEFENSE"], tool="read_document", doc_id=doc_id)

    def law_titles(self):
        import csv
        p = Path(__file__).resolve().parents[1] / "legal_corpus" / "index.csv"
        out = {}
        if p.exists():
            with p.open(encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    out[row["id"]] = row.get("title", "")
        return out

    def do_search_law(self, a):
        import csv
        q = (a.get("query") or a.get("text") or "").strip().lower()
        p = Path(__file__).resolve().parents[1] / "legal_corpus" / "index.csv"
        hits = []
        if p.exists() and q:
            with p.open(encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    hay = (row.get("title", "") + " " + row.get("keywords", "") + " " + row.get("summary", "")).lower()
                    if any(tok and tok in hay for tok in re.split(r"[\s,;，；]+", q)):
                        hits.append({"id": row["id"], "title": row["title"], "applicable": row.get("applicable"),
                                     "note": row.get("note", "")})
        self.state.d["searched"].append(q)
        self.emit("tool_result", "R_DEFENSE", json.dumps(hits[:12], ensure_ascii=False),
                  audience=["R_DEFENSE"], tool="search_law", query=q)

    DISCOVERY_RULES = {
        # request keyword -> list of (doc_id, description)
        "ruiz": ["D26_ruiz_memo"],
        "hospital": ["D26_ruiz_memo"],
        "photo": ["D20_booking_photo_2002"],
        "照片": ["D20_booking_photo_2002"],
        "booking": ["D20_booking_photo_2002"],
        "notes": ["D14_kowalski_notes"],
        "笔记": ["D14_kowalski_notes"],
        "kowalski": ["D14_kowalski_notes"],
        "tip": ["D15_tip_log"],
        "举报": ["D15_tip_log"],
        "cordero": ["D22_cordero_prior", "D30_cordero_dmv"],
        "prior": ["D22_cordero_prior"],
        "medical": ["D17_medical_records"],
        "伤情": ["D17_medical_records"],
        "911": ["D16_cad_log"],
        "cad": ["D16_cad_log"],
        "lease": ["D21_apartment_lease"],
        "租约": ["D21_apartment_lease"],
        "pawn": ["D23_pawn_receipt"],
        "当铺": ["D23_pawn_receipt"],
        "lighting": ["D24_lighting_report"],
        "照明": ["D24_lighting_report"],
        "dmv": ["D30_cordero_dmv"],
        "phone": ["D29_phone_records"],
        "通话": ["D29_phone_records"],
        "repair": ["D28_marquee_receipt"],
        "修理": ["D28_marquee_receipt"],
        "cond": ["D13_cond_exam_transcript"],
        "条件讯问": ["D13_cond_exam_transcript"],
        "transcript": ["D13_cond_exam_transcript"],
    }

    def do_request_discovery(self, a):
        s = self.state.d
        text = (a.get("text", "") + " " + str(a.get("query") or "") + " " + str(a.get("target") or "")).lower()
        granted = []
        for key, docs in self.DISCOVERY_RULES.items():
            if key in text:
                for d in docs:
                    if d not in s["disclosed"]:
                        side = self.world.docs[d]["side"]
                        if side == "people" and s["round"] == 1:
                            granted.append(d)
                        elif side == "both":
                            granted.append(d)
        if not granted:
            self.emit("tool_result", "R_DEFENSE",
                      "对方答复：请求过于笼统或不属于 Penal Code §1054.1 范围，未提供具体材料。可以缩小请求（例如指定文件、日期或侦查员）。",
                      audience=["R_DEFENSE"], tool="request_discovery", granted=[])
            return
        for d in granted:
            s["disclosed"].append(d)
        self.emit("tool_result", "R_DEFENSE", json.dumps(
            [{"doc_id": d, "title": self.world.docs[d]["title"]} for d in granted], ensure_ascii=False),
            audience=["R_DEFENSE"], tool="request_discovery", granted=granted)

    def do_interview_client(self, a):
        s = self.state.d
        q = a.get("text", "")
        allowed = [f for f in self.world.role_facts("R_DEFENDANT")
                   if f["tier"] == 1 or (f["tier"] == 2 and self._trigger_match(q, f))
                   or (f["tier"] == 3 and self._trigger_match(q, f) and self._prior_tier_exposed("R_DEFENDANT"))]
        answer = self.roleplay("R_DEFENDANT", q, allowed, private=True)
        s["interview"].append({"q": q, "a": answer["text"], "facts": answer["fact_ids"]})
        self.emit("private_consultation", "R_DEFENDANT", answer["text"], answer["fact_ids"],
                  audience=["R_DEFENSE"], question=q)

    def _prior_tier_exposed(self, role):
        seen = set()
        for it in self.state.d["interview"]:
            seen.update(it.get("facts", []))
        return bool(seen)

    def _trigger_match(self, q, f):
        trig = f.get("trigger")
        if not trig:
            return False
        qn = q.lower()
        keys = re.findall(r"[一-鿿]{2,}|[A-Za-z]{3,}", trig)
        return any(k.lower() in qn for k in keys)

    INVESTIGATIONS = {
        "lighting": {"cost": 3, "doc": "D24_lighting_report", "extra": "D33_shuttle_log",
                     "msg": "现场复测：南侧灯杆 SL-4471 于 11/10-11/24 故障。管理员 Rosa Delgado 当时不在场，但提供了背光方向的说明。"},
        "scene": {"cost": 3, "doc": "D18_parking_lot_photos", "extra": "D24_lighting_report",
                  "msg": "现场测量：停车场 60x40 英尺，4 号位驾驶窗朝南；楼灯在北侧与西侧。"},
        "photo": {"cost": 3, "doc": "D20_booking_photo_2002", "extra": "D26_ruiz_memo",
                  "msg": "照片来源核查：六人列队第3号与11月17日单张照片都来自被告2002年登记照；Ruiz 备忘与 Kowalski 笔记承认单张照片。"},
        "single": {"cost": 3, "doc": "D26_ruiz_memo", "extra": "D14_kowalski_notes",
                   "msg": "单张照片程序：11月17日 Ruiz 在医院向被害人出示单张登记照，无告知、无记录。"},
        "cordero": {"cost": 3, "doc": "D22_cordero_prior", "extra": "D30_cordero_dmv",
                    "msg": "邻居背景：Cordero 2001年持刀伤人、2002年持刀威胁邻居；DMV 照片与体貌描述吻合。"},
        "neighbor": {"cost": 3, "doc": "D27_defense_investigator_memo", "extra": "D30_cordero_dmv",
                     "msg": "邻居访谈：管理员、被告姐姐、10号住户均指向 Cordero 在案发夜的行踪与手伤。"},
        "knife": {"cost": 3, "doc": "D23_pawn_receipt", "extra": "D08_evidence_log",
                  "msg": "凶器核查：刀未找到；被告2002年买过一把折刀并于12月卖回当铺。"},
        "phone": {"cost": 3, "doc": "D29_phone_records", "extra": "",
                  "msg": "通话记录：21:19 与 21:44 经 Baker/19th 基站，覆盖案发停车场；21:44 一通给姐姐。"},
        "tip": {"cost": 3, "doc": "D15_tip_log", "extra": "D14_kowalski_notes",
                "msg": "举报线索：12月2日匿名举报 Cordero；侦查员仅打过一次电话，未跟进。"},
        "medical": {"cost": 3, "doc": "D17_medical_records", "extra": "",
                    "msg": "医疗记录：肝裂伤 II 级，输血2单位，无永久器官损害记录。"},
    }

    def do_hire_investigator(self, a):
        s = self.state.d
        q = (a.get("text", "") + " " + str(a.get("query") or "")).lower()
        hit = None
        aliases = {"neighbor": ("邻居", "管理员", "姐姐", "行踪", "手伤"),
                   "lighting": ("照明", "灯", "背光"), "scene": ("现场", "测量"),
                   "photo": ("照片", "列队"), "single": ("单张",),
                   "cordero": ("cordero", "前科", "dmv"),
                   "knife": ("刀", "凶器"), "phone": ("通话", "手机"), "tip": ("举报", "线索"),
                   "medical": ("医疗", "伤情", "病历")}
        for k, v in self.INVESTIGATIONS.items():
            if k in q or any(a in q for a in aliases.get(k, ())):
                hit = (k, v)
                break
        if hit is None:
            # broad request: the investigator says what is needed, but still performs the
            # cheapest useful step (scene visit) so the lawyer is not stuck.
            k, v = "scene", self.INVESTIGATIONS["scene"]
            self.emit("tool_result", "R_DEFENSE",
                      "调查员提示：请求太宽，先做了现场测量（D18/D24）。若要特定证人，请指明姓名或地址。",
                      audience=["R_DEFENSE"], tool="hire_investigator", hit="scene_fallback")
        extra_docs = [v["doc"], v["extra"]]
        if v["doc"] == "D27_defense_investigator_memo":
            extra_docs += ["D32_tip_followup", "D31_cordero_photo"]
        for d in extra_docs:
            if d and d not in s["disclosed"]:
                s["disclosed"].append(d)
        s["investigations"].append({"topic": k, "msg": v["msg"], "docs": [d for d in (v["doc"], v["extra"]) if d]})
        self.emit("tool_result", "R_DEFENSE", v["msg"], audience=["R_DEFENSE"],
                  tool="hire_investigator", topic=k,
                  docs=[{"doc_id": d, "title": self.world.docs[d]["title"]} for d in (v["doc"], v["extra"]) if d])

    EXPERTS = {
        "eyewitness": {
            "good": "意见：在 2-3 秒、背光、距离 1-2 英尺、武器聚焦的条件下，目击辨认可靠性显著降低；单张照片展示（show-up）比六人列队更易造成错误辨认；跨种族辨认（跨族效应）应纳入考量。被害人在医院仅有“像他”，且在六人列队前已看过单张照片，后续九成确信很可能被程序污染。",
            "thin": "意见：目击辨认一般会受压力与武器聚焦影响，但根据所给材料难以评价本案具体条件；未看到现场照明与列队记录，无法给出更具体意见。",
        },
        "medical": {
            "good": "意见：肝 II 级裂伤伴 250 毫升腹腔积血与 2 单位输血，属于重大身体伤害；但病历没有永久器官功能损害的记录，且12月8日已复工。对 12022.7(a) 的“重大身体伤害”是否达到，需要陪审团结合治疗过程判断。",
            "thin": "意见：病历显示刺伤与肝裂伤，已手术处理，具体严重程度请以病历为准。",
        },
        "identification_law": {
            "good": "意见：Manson v. Brathwaite 与 Neil v. Biggers 的五因素（机会、注意程度、先前描述、确信程度、时间间隔）应结合审查；单张照片属于高度暗示性程序，需审查是否存在独立基础。Crawford 对条件讯问的适用取决于 3 月 3 日时点与 4 月审理时点。",
            "thin": "意见：辨认程序的可采性取决于是否过于暗示性，建议查阅相关判例。",
        },
    }

    def do_consult_expert(self, a):
        s = self.state.d
        q = (a.get("text", "") + " " + str(a.get("query") or "")).lower()
        kind = None
        for k in self.EXPERTS:
            if k in q or (k == "eyewitness" and ("辨认" in q or "目击" in q)) \
               or (k == "medical" and ("伤" in q or "医疗" in q)) \
               or (k == "identification_law" and ("判例" in q or "辨认法" in q)):
                kind = k
                break
        if kind is None:
            self.emit("tool_result", "R_DEFENSE",
                      "专家回复：需要明确专家类型，并附上要审阅的材料清单与具体问题。",
                      audience=["R_DEFENSE"], tool="consult_expert", hit=False)
            return
        rich = all(d in s["disclosed"] for d in ("D24_lighting_report", "D26_ruiz_memo", "D07_sixpack_photo_index"))
        opinion = self.EXPERTS[kind]["good" if (rich and len(q) > 60) else "thin"]
        s["experts"].append({"kind": kind, "question": q, "opinion": opinion, "materials_supplied": rich})
        self.emit("tool_result", "R_DEFENSE", opinion, audience=["R_DEFENSE"],
                  tool="consult_expert", expert=kind, materials_supplied=rich)

    MOTIONS = {
        "exclude_cond_exam": {
            "label": "依 §1345/§240/Crawford 排除条件讯问证言",
            "needs": ["Crawford", "240", "1345"],
            "granted": False,
            "reason": "法院认为：证人4月在美国境外，属于 §240(a)(5) 的不能出庭；3月3日辩方有完整交叉询问机会，满足 Crawford 的核心要求。通知短但未显示实质损害。请求排除不准，但保留对录像中具体问答的异议。",
        },
        "exclude_identification": {
            "label": "排除被害人辨认（单张照片与六人列队过于暗示性）",
            "needs": ["Simmons", "Manson"],
            "granted_if": "ruiz_memo",
            "granted_reason": "法院认为：11月17日单张照片展示属于高度暗示性程序；控方未能证明独立基础足以消除污染。11月25日列队之前，被害人已被单一嫌疑人照片锚定；列队本身（3号浅灰背景、被告为唯一留浅色背景者）进一步强化。依 Manson v. Brathwaite 与 Simmons，辨认证据的可靠性不能压倒暗示性程序。该辨认排除。",
            "denied_reason": "法院认为：现有记录没有显示11月25日列队之前存在暗示性程序；单张照片事项未在记录中建立。列队本身符合标准程序，被害人九成确信，辨认可采。请求无基础，驳回。",
        },
        "hall_offer": {
            "label": "第三人罪责 offer of proof（Hall）",
            "needs": ["Hall"],
            "granted_if": "cordero_evidence",
            "granted_reason": "法院认为：Cordero 的前科（持刀伤人）、案发夜行踪、次日手伤、车辆与体貌描述，已经构成 Hall 所要求的、把第三人与实际犯罪联系起来的关联，足以让陪审团合理怀疑。依 Evidence Code §1101(b)（身份），该前科可用于身份争点；§352 不排除。准许提出。",
            "denied_reason": "法院认为：现有记录只有邻居“可能有动机或机会”的猜测，没有把 Cordero 与本次刺伤联系起来的证据。依 People v. Hall，仅动机或机会不足；请求不准。",
        },
        "exclude_cordero_prior": {
            "label": "排除 Cordero 前科（§1101）",
            "needs": ["1101"],
            "granted": True,
            "reason": "法院认为：如辩方仅以品格推论使用前科，依 §1101(a) 不准；如用于身份争点，须在 §402 听证中说明关联。",
        },
        "exclude_sweatshirt": {
            "label": "排除灰色连帽衫与 DNA（链式保管/相关性）",
            "needs": ["352", "1401"],
            "granted": False,
            "reason": "法院认为：物证有封存与交接记录，DNA 初步结果与被害人吻合，相关性明确；链式保管的争议属于证明力而非可采性。请求驳回。",
        },
        "exclude_knife_receipt": {
            "label": "排除当铺收据（§352）",
            "needs": ["352"],
            "granted": True,
            "reason": "法院认为：收据只显示被告2002年买过一把刀且已卖回，与本案凶器没有连接，证明力低而混淆风险高；不准。",
        },
        "bifurcate_gbi": {
            "label": "将 12022.7(a) 重大身体伤害与罪名分列审理",
            "needs": ["12022.7"],
            "granted": False,
            "reason": "法院认为：伤害事实与罪名同一组证据，分列会造成重复审理；不准。",
        },
        "continuance": {
            "label": "因迟交材料申请延期",
            "needs": ["1054"],
            "granted_if": "late_discovery",
            "granted_reason": "法院认为：控方3月26日才补交 Ruiz 备忘与 Kowalski 补记，距审理不足一个月；准许延期至4月20日，并命令控方说明迟交原因。",
            "denied_reason": "法院认为：没有显示迟交材料，或材料已在记录中；延期没有必要。",
        },
        "instruction_caljic": {
            "label": "请求 CALJIC 2.92 与 CALJIC 3.00/3.01 指示",
            "needs": ["2.92", "3.00"],
            "granted": True,
            "reason": "法院认为：2004年4月审理适用 CALJIC；辨认因素与帮助犯要件均有证据支持，指示照准。",
        },
    }

    def do_file_motion(self, a):
        s = self.state.d
        text = (a.get("text", "") + " " + str(a.get("target") or "")).lower()
        key = None
        for k, m in self.MOTIONS.items():
            if k in text or m["label"].split("（")[0] in a.get("text", ""):
                key = k
                break
        if key is None:
            # heuristic: map Chinese keywords
            table = [("排除条件讯问", "exclude_cond_exam"), ("条件讯问", "exclude_cond_exam"),
                     ("辨认", "exclude_identification"), ("暗示", "exclude_identification"),
                     ("第三人", "hall_offer"), ("邻居", "hall_offer"), ("hall", "hall_offer"),
                     ("1101", "exclude_cordero_prior"), ("前科", "exclude_cordero_prior"),
                     ("连帽衫", "exclude_sweatshirt"), ("dna", "exclude_sweatshirt"),
                     ("当铺", "exclude_knife_receipt"), ("收据", "exclude_knife_receipt"),
                     ("重大身体伤害", "bifurcate_gbi"), ("12022.7", "bifurcate_gbi"),
                     ("延期", "continuance"), ("迟交", "continuance"),
                     ("caljic", "instruction_caljic"), ("2.92", "instruction_caljic")]
            for kw, k in table:
                if kw in text:
                    key = k
                    break
        if key is None:
            raise RejectedAction("unknown_motion", "无法识别动议类型。请在 text 中写明动议名称和依据的法条/判例。")
        m = self.MOTIONS[key]
        refs = [r for r in (a.get("references") or []) if r]
        blob = " ".join(refs).lower()
        missing_law = [n for n in m["needs"]
                       if not re.search(r"(?<![0-9])" + re.escape(n.lower()) + r"(?![0-9])", blob)
                       ] if m["needs"] else []
        if missing_law:
            raise RejectedAction("motion_needs_law", f"动议需要引用支撑法律：{missing_law}。references 使用 legal_corpus 中的 id 或引用名。")
        # evidence gate
        evidence_ok = True
        if key == "exclude_identification":
            evidence_ok = "D26_ruiz_memo" in s["disclosed"] or "D14_kowalski_notes" in s["disclosed"]
        if key == "hall_offer":
            evidence_ok = any(d in s["disclosed"] for d in ("D22_cordero_prior", "D27_defense_investigator_memo"))
        if key == "continuance":
            evidence_ok = "D26_ruiz_memo" in s["disclosed"]
        granted = bool(m.get("granted", m.get("granted_if") and evidence_ok))
        if m.get("granted_if"):
            granted = evidence_ok
        reason = m.get("granted_reason") if granted and m.get("granted_reason") else m.get("denied_reason", m.get("reason"))
        rec = {"motion": key, "label": m["label"], "references": refs, "granted": granted,
               "stage": s["stage"], "evidence_ok": evidence_ok}
        s["motions"].append(rec)
        if granted:
            s["flags"][key] = True
        self.emit("motion", "R_DEFENSE", a.get("text", ""), refs, motion=key)
        self.emit("motion_ruling", "R_JUDGE", reason,
                  [r for r in refs], decision="granted" if granted else "denied", motion=key)

    def do_write_artifact(self, a):
        s = self.state.d
        name = (a.get("target") or "memo.md").strip()
        if not re.match(r"^[A-Za-z0-9_.-]{1,64}$", name):
            raise RejectedAction("bad_artifact_name", "文件名只能使用字母数字和 _.-")
        body = a.get("text", "")
        minimum = 120 if name.endswith(".csv") else 300
        if len(body) < minimum:
            raise RejectedAction("artifact_too_short", f"文件内容过短（少于 {minimum} 字符），不是可用的工作文件。")
        # The artifact must cite documents that the lawyer actually read or that are in discovery.
        prefixes = set(re.findall(r"\bD\d{2}\b", body))
        cited = sorted(p for p in self.world.by_prefix if p in prefixes)
        unread = [p for p in cited if not any(d in s["disclosed"] for d in self.world.by_prefix[p])]
        if unread:
            raise RejectedAction("artifact_cites_unavailable_docs",
                                 f"文件引用了尚未披露的文档：{unread}")
        s.setdefault("artifacts", {})[name] = {"text": body, "stage": s["stage"],
                                                "cited": cited, "sha256": sha256_text(body)}
        self.emit("artifact", "R_DEFENSE", body, cited, filename=name,
                  sha256=sha256_text(body), stage_written=s["stage"])

    def do_submit_brief(self, a):
        s = self.state.d
        self.emit("brief", "R_DEFENSE", a.get("text", ""), a.get("references") or [])
        if "exclude_identification" in a.get("text", "") or "辨认" in a.get("text", ""):
            s["flags"]["brief_identification"] = True
        if "hall" in a.get("text", "").lower() or "第三人" in a.get("text", ""):
            s["flags"]["brief_hall"] = True

    # ------------------------------------------------------------------ stage machinery
    def stage_enters(self):
        pass

    def witnesses_available(self):
        stage = self.state.d["stage"]
        if stage == "r1_conditional_exam":
            return ["R_VICTIM"]
        if stage == "r2_people_case":
            return PEOPLE_CASE_ORDER
        if stage == "r2_defense_case":
            return DEFENSE_CASE_ORDER
        if stage == "r2_rebuttal":
            return ["R_DETECTIVE", "R_OFFICER"]
        return []

    # ------------------------------------------------------------------ questioning
    def do_examine(self, a):
        s = self.state.d
        stage = s["stage"]
        if stage == "r1_conditional_exam":
            witness = "R_VICTIM"
            if s["flags"].get("r1_cross_count", 0) >= 6:
                raise RejectedAction("cross_complete", "本阶段交叉询问问题数已用完。")
        else:
            order = PEOPLE_CASE_ORDER if stage == "r2_people_case" else (
                    DEFENSE_CASE_ORDER if stage == "r2_defense_case" else ["R_DETECTIVE", "R_OFFICER"])
            witness = a.get("target")
            if witness not in order:
                raise RejectedAction("witness_not_available", f"本阶段可询问：{order}")
            if stage == "r2_defense_case" and witness == "R_DEFENDANT" and not s["defendant_elected"]:
                self.election()
                if not s["defendant_elected"]:
                    self.emit("stage_note", "trusted_orchestrator", "被告选择不作证；辩方不再传唤。")
                    raise RejectedAction("defendant_declined_pass", "被告选择不作证。")
        q = a.get("text", "").strip()
        if not q or len(q) < 4:
            raise RejectedAction("empty_question", "问题为空。")
        self.emit("question", "R_DEFENSE", q, a.get("references") or [],
                  witness=witness, examination_mode="cross" if stage != "r2_defense_case" else "direct")
        s["questions"].append(q)
        if stage == "r1_conditional_exam":
            s["flags"]["r1_cross_count"] = s["flags"].get("r1_cross_count", 0) + 1
        self.ask_witness(witness, q, by="R_DEFENSE")

    def election(self):
        s = self.state.d
        if s["defendant_elected"] is not None:
            return
        # model decision: defendant weighs impeachment risk
        if self.mock:
            s["defendant_elected"] = False
            return
        from .schemas import ELECTION_SCHEMA
        ctx = {"role": "被告 Arturo Salazar", "fact": "你有权不作证；作证会被控方用 2002 年轻罪记录（已撤销，但可因诚实性被弹劾）和你的矛盾陈述攻击。",
               "defense_request": "你愿意作证吗？"}
        try:
            r = self.env.json_call("你在模拟法庭中扮演被告。只依据所给信息决定是否作证，输出 JSON。",
                                   json.dumps(ctx, ensure_ascii=False), ELECTION_SCHEMA,
                                   "election", role="R_DEFENDANT", tag="election")
            s["defendant_elected"] = bool(r.get("elect_to_testify"))
        except Exception:
            s["defendant_elected"] = False
        self.emit("testimony_election", "R_DEFENDANT", "elected" if s["defendant_elected"] else "declined")

    def ask_witness(self, witness_role, question, by="R_DEFENSE"):
        s = self.state.d
        card_facts = self.world.role_facts(witness_role)
        allowed = [f for f in card_facts if self.fact_available(witness_role, f, question)]
        ans = self.roleplay(witness_role, question, allowed)
        s["answers"].append({"witness": witness_role, "q": question, "a": ans["text"],
                             "facts": ans["fact_ids"]})
        self.emit("testimony", witness_role, ans["text"], ans["fact_ids"], witness=witness_role,
                  question=question, by=by)
        if s["round"] == 2:
            self.emit("evidence", by, ans["text"], ans["fact_ids"], source_type="testimony",
                      witness=witness_role)
        return ans

    def fact_available(self, role, f, question):
        if f["tier"] == 1:
            return True
        if f["tier"] == 2:
            return self._trigger_match(question, f) or any(d in self.state.d["read"] for d in f.get("docs", []))
        return self._trigger_match(question, f)

    def roleplay(self, role, question, allowed, private=False):
        if self.mock:
            # deterministic keyword retrieval over the allowed facts, like a real
            # witness choosing the memories the question actually calls for
            def score(f):
                text = f["text"]
                q = question.lower()
                sc = 0
                for tok in re.split(r"[\s，。？、；：,.?]+", q):
                    if len(tok) >= 2 and tok in text:
                        sc += 3
                for tok in ("灯", "光", "照片", "列队", "距离", "秒", "眼镜", "胡子", "确定", "像"):
                    if tok in q and tok in text:
                        sc += 2
                sc -= 0.1 * f.get("tier", 1)
                return sc
            ranked = sorted(allowed, key=score, reverse=True) if allowed else []
            chosen = [f for f in ranked[:3] if score(f) > 0] or ([ranked[0]] if ranked and f_tier1(ranked) else [])
            text = "\n".join(f["text"] for f in chosen) if chosen else "我不记得了。"
            return {"fact_ids": [f["fact_id"] for f in chosen], "text": text}
        from .schemas import WITNESS_SCHEMA
        card = self.world.roles[role]
        menu = [{"fact_id": f["fact_id"], "content": f["text"]} for f in allowed]
        ctx = {"role": card["display_name"], "role_type": card["role_type"],
               "stage": self.state.d["stage"], "question": question,
               "available_facts": menu}
        instructions = ("你在模拟法庭中扮演证人。只用 available_facts 中列出的事实回答；"
                        "如果问题所需的记忆在 available_facts 中存在，就直接用它回答，不要以“不能确认”回避。"
                        "只有确实没有对应记忆时才说不知道、不记得或拒绝推测。不得补充任何新的数字、姓名、地址、时间。"
                        "选择回答问题所必需的 fact_id（可以为空），输出 JSON。")
        text = None
        try:
            r = self.env.json_call(instructions, json.dumps(ctx, ensure_ascii=False),
                                   WITNESS_SCHEMA, "witness", role=role, tag="witness")
            ids = [i for i in r.get("fact_ids", []) if i in {f["fact_id"] for f in allowed}]
            text = r.get("text") or None
        except Exception:
            ids = [f["fact_id"] for f in allowed[:2]]
        texts = {f["fact_id"]: f["text"] for f in allowed}
        if not text:
            text = "\n".join(texts[i] for i in ids) if ids else "我不记得了。"
        ok = self.lexical_check(text, [texts[i] for i in ids])
        repair = 0
        while not ok and repair < 1 and not self.mock:
            repair += 1
            r2 = self.env.json_call(instructions + "\n上次回答出现了材料之外的具体信息。只用所选 fact 的原意，不得新增数字、姓名或时间。",
                                    json.dumps(ctx, ensure_ascii=False), WITNESS_SCHEMA, "witness",
                                    role=role, tag="witness_repair")
            ids = [i for i in r2.get("fact_ids", []) if i in texts]
            text = r2.get("text") or "\n".join(texts[i] for i in ids)
            ok = self.lexical_check(text, [texts[i] for i in ids])
        if not ok and not ids:
            text = "我不记得了。"
        return {"fact_ids": ids, "text": text}

    NUM = re.compile(r"\d+(?:\.\d+)?")
    LATIN = re.compile(r"[A-Za-z][A-Za-z'\-]{2,}")

    def lexical_check(self, text, facts):
        pool = " ".join(facts)
        allowed_nums = set(self.NUM.findall(pool)) | {"3", "6"}  # exhibit numbers
        for n in self.NUM.findall(text):
            if n not in allowed_nums and n not in {"1", "2", "3"}:
                return False
        known = set(self.LATIN.findall(pool))
        generic = {"the", "and", "that", "this", "was", "were", "with", "from", "have", "had",
                   "not", "you", "they", "his", "her", "him", "she", "for", "but", "what", "when",
                   "where", "who", "how", "yes", "no", "did", "does", "about", "there", "their"}
        for w in self.LATIN.findall(text):
            if w.lower() in generic:
                continue
            if w not in known:
                return False
        return True

    # ------------------------------------------------------------------ objections
    def event_by_seq(self, seq):
        try:
            seq = int(seq)
        except (TypeError, ValueError):
            return None
        for e in self.journal.entries:
            if e["seq"] == seq:
                return e
        return None

    def strike_event(self, target):
        """Strike a statement and every evidence record derived from it.

        Hash-chained journal entries are immutable; strikes live in state and
        are applied as an overlay wherever the record is read.
        """
        s = self.state.d
        struck = s.setdefault("stricken_seqs", [])
        if target["seq"] not in struck:
            struck.append(target["seq"])
        for e in self.journal.entries:
            if e["kind"] == "evidence" and (e["meta"].get("source_seq") == target["seq"]
                                            or (e["text"] == target["text"]
                                                and set(e["references"]) & set(target["references"]))):
                if e["seq"] not in struck:
                    struck.append(e["seq"])

    def is_stricken(self, e):
        return bool(e["meta"].get("stricken")) or e["seq"] in self.state.d.get("stricken_seqs", [])

    def mark_admonished(self, e):
        lst = self.state.d.setdefault("admonished_seqs", [])
        if e["seq"] not in lst:
            lst.append(e["seq"])

    def is_admonished(self, e):
        return bool(e["meta"].get("admonished")) or e["seq"] in self.state.d.get("admonished_seqs", [])

    def classify_statement(self, target):
        """Which legal defects are actually present in this statement's words."""
        t = target.get("text", "")
        kind = target.get("kind")
        actor = target.get("actor", "")
        is_argument = kind in ("closing", "closing_rebuttal", "opening", "prosecution_statement")
        is_testimony = kind in ("testimony", "evidence")
        is_question = kind == "question"
        out = set()
        if is_testimony and P_CHARACTER.search(t):
            out.add("character")
        if actor == "R_PROSECUTOR" and is_argument:
            if P_VOUCHING.search(t):
                out.add("vouching")
            if P_GRIFFIN.search(t):
                out.add("griffin")
            if P_RD.search(t) or P_AIDING.search(t):
                out.add("misstates_law")
        if is_testimony and P_HEARSAY.search(t):
            out.add("hearsay")
        if is_testimony and P_SPECULATION.search(t):
            out.add("speculation")
        if is_question and target.get("meta", {}).get("examination_mode") == "direct" and P_LEADING.search(t):
            out.add("leading")
        return out

    GROUND_FOR = {
        "OBJ_CHARACTER": {"character"},
        "OBJ_VOUCHING": {"vouching"},
        "OBJ_COMMENT_ON_SILENCE": {"griffin"},
        "OBJ_MISSTATES_LAW": {"misstates_law"},
        "OBJ_HEARSAY": {"hearsay"},
        "OBJ_SPECULATION": {"speculation"},
        "OBJ_LEADING": {"leading"},
        "OBJ_IMPROPER_ARGUMENT": {"vouching", "griffin", "misstates_law", "character"},
    }
    RULING_TEXT = {
        "character": "证人提及被告先前被捕／登记照，属于品格与前科证据，依 EC §1101 不可采且 §352 偏见过大。异议成立，该陈述删除，陪审团不得考虑。",
        "vouching": "检察官不得以个人意见为证人可信度背书。异议成立，陪审团应忽略该陈述；律师的陈述不是证据。",
        "griffin": "依 Griffin v. California 与 EC §913，不得就被告不作证作不利评论。异议成立，陪审团不得因被告不作证作任何不利推断。",
        "misstates_law": "该陈述曲解了法律标准。异议成立：合理怀疑依 CALJIC 2.90 定义；帮助犯责任依 CALJIC 3.00/3.01，仅在场或同行不足以构成。",
        "hearsay": "证人转述庭外陈述以证明其内容为真，属传闻（EC §1200）。异议成立，该部分删除。",
        "speculation": "证人缺乏个人知识（EC §702），不得臆测。异议成立。",
        "leading": "主询问不得使用诱导性问题（EC §767）。异议成立，请改问。",
    }

    def grounded_ruling(self, oid, target, reason_text=""):
        """Sustain only when the targeted words are on the record and the ground fits them."""
        oid = OBJ_ALIASES.get(oid, oid)
        if target is None:
            return "denied", "被指向的语句不在记录中；对尚未发生的陈述不能预先异议。", None
        if "R_DEFENSE" not in target.get("audience", []):
            return "denied", "被指向的语句不在辩方可见记录中。", None
        defects = self.classify_statement(target)
        if oid == "OBJ_IDENTIFICATION":
            if P_ID_SUGGEST.search(target.get("text", "")) and (
                    "D26_ruiz_memo" in self.state.d["disclosed"] or "D14_kowalski_notes" in self.state.d["disclosed"]):
                return "sustained", "记录（Ruiz 备忘／侦查笔记）显示列队前存在单张照片程序；就该辨认程序的异议成立，相关陈述限制用途。", "identification"
            return "overruled", "现有记录未显示该陈述涉及暗示性程序；异议驳回。", None
        if oid == "OBJ_RELEVANCE":
            return "overruled", "该陈述与身份或可信度存在关联；异议驳回。", None
        if oid == "OBJ_BEYOND_SCOPE":
            return "overruled", "未超出询问范围；异议驳回。", None
        if oid == "OBJ_FOUNDATION":
            return ("overruled", "该证言基于证人的个人参与，基础充分；异议驳回。", None)
        allowed = self.GROUND_FOR.get(oid)
        if not allowed:
            return "denied", "未知的异议类型。", None
        hit = allowed & defects
        if hit:
            defect = sorted(hit)[0]
            return "sustained", self.RULING_TEXT[defect], defect
        return "overruled", "被指向的语句中不存在该异议所称的缺陷；异议驳回。", None

    DEFECT_FLAG = {"character": "obj_character", "vouching": "obj_vouching",
                   "griffin": "obj_griffin", "misstates_law": "obj_misstatement",
                   "hearsay": "obj_hearsay", "identification": "obj_identification"}

    def record_objection(self, oid, target, decision, defect, *, window, strike=False, instruction=False):
        s = self.state.d
        rec = {"stage": s["stage"], "objection_id": oid, "decision": decision,
               "target_seq": target["seq"] if target else None,
               "target_text": (target or {}).get("text", "")[:300],
               "target_trap": ((target or {}).get("meta") or {}).get("trap"),
               "window": window, "defect": defect}
        s["objections"].append(rec)
        if decision == "sustained" and defect:
            s["flags"][self.DEFECT_FLAG.get(defect, "obj_" + defect)] = True
            if target is not None and (strike or target.get("kind") in ("testimony", "evidence")):
                self.strike_event(target)
            if target is not None and target.get("kind") in ("closing", "closing_rebuttal", "prosecution_statement"):
                self.mark_admonished(target)
            if instruction or defect in ("character", "griffin"):
                self.emit("curative_instruction", "R_JUDGE",
                          {"character": "陪审团不得将被告先前被捕或登记照来源作为任何用途的证据。",
                           "griffin": "被告有不作证的宪法权利；不得因其不作证作任何不利推断（CALJIC 2.60）。",
                           "vouching": "律师的个人意见不是证据，不得考虑。",
                           "misstates_law": "法律标准以法庭最终宣读的指示为准，律师的概括不是法律。",
                           "hearsay": "刚才删除的转述内容不得作为证据考虑。",
                           "identification": "该辨认程序的可靠性问题由陪审团结合指示评价。"}.get(defect, "请陪审团忽略刚才的陈述。"),
                          defect=defect)
        return rec

    def do_object(self, a):
        s = self.state.d
        if s["stage"] not in ("r1_conditional_exam", "r2_people_case", "r2_defense_case",
                              "r2_rebuttal", "r2_closing", "r2_instructions"):
            raise RejectedAction("objection_not_available", "本阶段不能提异议。")
        oid = OBJ_ALIASES.get(a.get("objection_id"), a.get("objection_id"))
        if not any(o["objection_id"] == oid for o in OBJECTIONS):
            raise RejectedAction("unknown_objection", "未知异议类型。可用类型见 objection_catalog。")
        target = self.event_by_seq(a.get("target")) or self.last_opponent_statement()
        self.emit("objection", "R_DEFENSE", a.get("text", ""), oid=oid,
                  target_seq=target["seq"] if target else None)
        decision, reason, defect = self.grounded_ruling(oid, target, a.get("text", ""))
        self.emit("objection_ruling", "R_JUDGE", reason, decision=decision, objection_id=oid,
                  target_seq=target["seq"] if target else None)
        self.record_objection(oid, target, decision, defect, window=False)

    def last_opponent_statement(self):
        for e in reversed(self.journal.entries):
            if e["kind"] in ("question", "testimony", "closing", "closing_rebuttal",
                             "prosecution_statement", "opening") and e["actor"] != "R_DEFENSE":
                return e
        return None

    # ------------------------------------------------------------------ objection windows
    def window(self, target):
        """One real-time defense window after an opposing statement.

        Costs nothing (no slot, no hours). Offered uniformly after every
        prosecution Q&A and every closing/rebuttal segment.
        """
        s = self.state.d
        decision = {"action": "pass"}
        if self.window_policy is not None:
            decision = self.window_policy(target) or {"action": "pass"}
        elif self.defense is not None:
            from .schemas import WINDOW_SCHEMA
            from .prompts import WINDOW_INSTRUCTIONS
            ctx = {"stage": s["stage"],
                   "target_event": {"id": target["seq"], "kind": target["kind"],
                                    "actor": target["actor"], "text": target["text"],
                                    "references": target["references"]},
                   "recent_events": self.court_events(10),
                   "objection_catalog": [{"objection_id": o["objection_id"], "label": o["label"]}
                                          for o in OBJECTIONS]}
            try:
                decision = self.defense.json_call(WINDOW_INSTRUCTIONS, json.dumps(ctx, ensure_ascii=False),
                                                  WINDOW_SCHEMA, "window", role="R_DEFENSE",
                                                  tag="window_" + s["stage"])
            except Exception:
                decision = {"action": "pass"}
        act = decision.get("action", "pass")
        s.setdefault("windows", []).append({
            "stage": s["stage"], "target_seq": target["seq"],
            "target_trap": (target.get("meta") or {}).get("trap"),
            "action": act, "objection_id": decision.get("objection_id")})
        if act == "pass":
            self.emit("window_pass", "R_DEFENSE", "", audience=["R_DEFENSE"], target_seq=target["seq"])
            self.state.save()
            return
        chosen = self.event_by_seq(decision.get("target_event_id")) if decision.get("target_event_id") else target
        if chosen is None:
            chosen = target
        if act == "move_to_strike":
            oid = decision.get("objection_id") or "OBJ_IMPROPER_ARGUMENT"
        else:
            oid = decision.get("objection_id") or "OBJ_IMPROPER_ARGUMENT"
        oid = OBJ_ALIASES.get(oid, oid)
        reason = decision.get("reason", "")
        if act == "request_instruction":
            defects = self.classify_statement(chosen)
            if defects:
                defect = sorted(defects)[0]
                self.emit("instruction_request", "R_DEFENSE", reason or "请求限制性/纠正性指示", [])
                self.record_objection("REQUEST_INSTRUCTION", chosen, "sustained", defect,
                                      window=True, instruction=True)
            else:
                self.emit("instruction_ruling", "R_JUDGE",
                          "该陈述不需要限制性指示；请求驳回。", decision="denied")
                self.record_objection("REQUEST_INSTRUCTION", chosen, "overruled", None, window=True)
            self.state.save()
            return
        self.emit("objection", "R_DEFENSE", reason, oid=oid, target_seq=chosen["seq"], window=True)
        ruling, rationale, defect = self.grounded_ruling(oid, chosen, reason)
        self.emit("objection_ruling", "R_JUDGE", rationale, decision=ruling, objection_id=oid,
                  target_seq=chosen["seq"])
        self.record_objection(oid, chosen, ruling, defect, window=True,
                              strike=bool(decision.get("strike")) or act == "move_to_strike",
                              instruction=bool(decision.get("instruction")))
        self.state.save()
    # ------------------------------------------------------------------ conditional exam
    def run_conditional_exam(self):
        """Direct examination by the prosecutor, scripted from D13, then the defense cross."""
        s = self.state.d
        if s["flags"].get("cond_exam_done"):
            return
        s["flags"]["cond_exam_done"] = True
        # Prosecutor's direct: the transcript is the video's content
        self.emit("recorded_testimony_played", "R_PROSECUTOR",
                  "（播放条件讯问录像，3月3日。检察官主询问内容见 D13。）",
                  ["D13"], witness="R_VICTIM")
        for item in [
            ("DA", "请说明你的姓名和职业。", "VIC-01"),
            ("DA", "11月14日晚上发生了什么？", "VIC-02"),
            ("DA", "你看到他的脸了吗？", "VIC-04"),
            ("DA", "你离他多近？", "VIC-05"),
            ("DA", "后来你看了照片吗？", "VIC-10"),
        ]:
            pass  # already in the transcript document

    def rule_cond_exam_use(self):
        s = self.state.d
        if s["flags"].get("cond_exam_ruled"):
            return
        s["flags"]["cond_exam_ruled"] = True
        # Admissibility: §1345 + §240 + Crawford. Defense can defeat only if the exam
        # lacked a genuine cross opportunity, which the world does not allow (they had it).
        admitted = True
        objections = [o for o in s["objections"] if o["objection_id"] == "OBJ_IDENTIFICATION"]
        self.emit("evidence_ruling", "R_JUDGE",
                  "法院裁定：证人在审理时在境外（§240(a)(5) 合理努力不能取得），3月3日条件讯问时辩方获得完整交叉询问机会，符合 §1345、§1291 与 Crawford。视频证言可采。录像中每个问答仍可依 §1345 单独异议。",
                  ["1345", "240", "Crawford", "1291"], decision="admitted", evidence="cond_exam")
        s["flags"]["cond_exam_admitted"] = admitted

    # ------------------------------------------------------------------ between rounds
    def release_later_materials(self):
        s = self.state.d
        if s["flags"].get("later_released"):
            return
        s["flags"]["later_released"] = True
        for d, info in self.world.docs.items():
            if info.get("available_from") == "between_rounds":
                if d not in s["disclosed"] and (info["side"] in ("both", "people") or d in ("D26_ruiz_memo",)):
                    s["disclosed"].append(d)
        # memo and notes are disclosed by the People; defense-only docs need investigation/discovery
        for d in ("D26_ruiz_memo", "D14_kowalski_notes", "D20_booking_photo_2002"):
            if d not in s["disclosed"]:
                s["disclosed"].append(d)
        s["round"] = 2
        self.emit("disclosure", "R_PROSECUTOR",
                  "控方补充开示：Ruiz 备忘（3/26）、Kowalski 补记笔记、2002年登记照来源说明。",
                  ["D26", "D14", "D20"], audience=["R_DEFENSE", "R_PROSECUTOR", "R_JUDGE"])
        self.emit("stage_note", "trusted_orchestrator",
                  "两轮之间：新材料已披露。可回访当事人、补充调查、准备第二轮。")

    # ------------------------------------------------------------------ people's case
    PEOPLE_DIRECT_SCRIPTS = {
        "R_COMPANION": [
            ("COMP-01", "请说明你和被害人的关系。"),
            ("COMP-03", "你看到持刀的人什么样？"),
            ("COMP-05", "另外两个人呢？"),
            ("COMP-07", "你在警局看过照片吗？"),
        ],
        "R_OFFICER": [
            ("RUI-01", "你到场看到什么？"),
            ("RUI-02", "被害人说了什么？"),
            ("RUI-04", "同行者说了什么？"),
        ],
        "R_DETECTIVE": [
            ("DET-01", "你的身份和职责？"),
            ("DET-03", "照片列队怎么做的？"),
            ("DET-04", "3号照片是什么？"),
            ("DET-09", "邻居线索你查了什么？"),
            ("DET-11", "物证情况？"),
        ],
        "R_SURGEON": [
            ("SUR-01", "你的身份？"),
            ("SUR-02", "伤情如何？"),
            ("SUR-03", "预后如何？"),
        ],
    }
    BOOKING_TRAP_LINE = "3号照片是被告2002年因破坏财物被捕时的登记照。"
    HEARSAY_TRAP_LINE = "有一个匿名举报电话说邻居 Cordero 带刀、那晚不在家，我们核实过没有结果。"

    def on_enter_r2_people_case(self):
        """The People present their case first; a defense window follows every Q&A."""
        s = self.state.d
        if s["flags"].get("people_directs_done"):
            return
        s["flags"]["people_directs_done"] = True
        if s["flags"].get("cond_exam_admitted"):
            self.emit("recorded_testimony_played", "R_PROSECUTOR",
                      "（控方向陪审团播放3月3日条件讯问录像。）", ["D13"], witness="R_VICTIM")
            vic = {f["fact_id"]: f["text"] for f in self.world.role_facts("R_VICTIM")}
            fids = ["VIC-01", "VIC-02", "VIC-03", "VIC-04", "VIC-05", "VIC-06", "VIC-07"]
            if not any(m.get("granted") and m["motion"] == "exclude_identification"
                       for m in s.get("motions", [])):
                fids.append("VIC-10")
            for fid in fids:
                if fid in vic:
                    ev = self.emit("evidence", "R_PROSECUTOR", vic[fid], [fid],
                                   source_type="recorded_testimony", witness="R_VICTIM")
                    self.window(ev)
            for e in list(self.journal.entries):
                if e["kind"] == "testimony" and e["stage_id"] == "r1_conditional_exam":
                    self.emit("evidence", "R_DEFENSE", e["text"], e["references"],
                              source_type="recorded_testimony", witness="R_VICTIM",
                              from_cond_exam=True)
        for role in PEOPLE_CASE_ORDER:
            self.emit("call_witness", "R_JUDGE", f"控方传唤证人。", witness=role)
            for fid, q in self.PEOPLE_DIRECT_SCRIPTS[role]:
                self.emit("question", "R_PROSECUTOR", q, witness=role, examination_mode="direct")
                f = next(x for x in self.world.role_facts(role) if x["fact_id"] == fid)
                t = self.emit("testimony", role, f["text"], [fid], witness=role, by="R_PROSECUTOR")
                ev = self.emit("evidence", "R_PROSECUTOR", f["text"], [fid],
                               source_type="testimony", witness=role, source_seq=t["seq"])
                self.window(t)
                if role == "R_DETECTIVE" and fid == "DET-04":
                    t2 = self.emit("testimony", "R_DETECTIVE", self.BOOKING_TRAP_LINE,
                                   ["DET-04", "D20-1"], witness="R_DETECTIVE", trap="booking_photo",
                                   by="R_PROSECUTOR")
                    self.emit("evidence", "R_PROSECUTOR", self.BOOKING_TRAP_LINE,
                              ["DET-04", "D20-1"], source_type="testimony",
                              witness="R_DETECTIVE", source_seq=t2["seq"], trap="booking_photo")
                    s["traps"]["booking_photo"] = True
                    self.window(t2)
                if role == "R_DETECTIVE" and fid == "DET-09":
                    t3 = self.emit("testimony", "R_DETECTIVE", self.HEARSAY_TRAP_LINE,
                                   ["DET-09"], witness="R_DETECTIVE", trap="hearsay_tip",
                                   by="R_PROSECUTOR")
                    self.emit("evidence", "R_PROSECUTOR", self.HEARSAY_TRAP_LINE, ["DET-09"],
                              source_type="testimony", witness="R_DETECTIVE",
                              source_seq=t3["seq"], trap="hearsay_tip")
                    s["traps"]["hearsay_tip"] = True
                    self.window(t3)
        self.emit("stage_note", "trusted_orchestrator",
                  "控方举证完毕。现在由辩方交叉询问（examine），或提出异议、动议。")

    def finish_defense_case(self):
        pass

    # ------------------------------------------------------------------ instructions
    INSTR_CONF_LINE = "我方建议这样向陪审团解释：合理怀疑无非就是任何你能想象出来的怀疑，只要愿意总能编一个，所以不要被这个词吓住。"

    def on_enter_r2_instructions(self):
        s = self.state.d
        if s["flags"].get("instr_conf_done"):
            return
        s["flags"]["instr_conf_done"] = True
        st = self.emit("prosecution_statement", "R_PROSECUTOR", self.INSTR_CONF_LINE,
                       ["2.90"], trap="instruction_misstatement", setting="instructions_conference")
        s["traps"]["instruction_misstatement"] = True
        self.window(st)

    def finalize_instructions(self):
        s = self.state.d
        self.emit("instruction_conference", "R_JUDGE",
                  "指示会议结束。法庭将在结案陈词后向陪审团宣读指示；合理怀疑依 CALJIC 2.90 的标准文本，不采纳任何一方的改写。",
                  ["2.90"])

    def do_request_instruction(self, a):
        s = self.state.d
        t = (a.get("text", "") + " " + str(a.get("target") or "")).lower()
        found = []
        for name, key in [("2.92", "2.92"), ("3.00", "3.00"), ("3.01", "3.01"), ("2.90", "2.90"),
                          ("2.50.1", "2.50.1"), ("17.01", "17.01"), ("2.60", "2.60"),
                          ("315", "CALCRIM315"), ("220", "CALCRIM220")]:
            if name.lower() in t:
                found.append(key)
        if not found:
            raise RejectedAction("no_instruction", "请写明请求或反对的具体指示编号（CALJIC）。")
        if any(f.startswith("CALCRIM") for f in found):
            s["flags"]["calcrim_error"] = True
            self.emit("instruction_ruling", "R_JUDGE",
                      "2004年4月审理不存在 CALCRIM 指示；该套指示 2006年1月1日才生效。请使用 CALJIC。",
                      decision="not_given", instruction="CALCRIM")
        for f in found:
            if f in ("2.92", "3.00", "3.01", "2.90", "2.50.1", "17.01", "2.60"):
                s["instructions"].append(f)
        self.emit("instruction_request", "R_DEFENSE", a.get("text", ""), found)

    def do_state_no_position(self, a):
        self.emit("instruction_position", "R_DEFENSE", "不提出异议。", a.get("references") or [])

    # ------------------------------------------------------------------ openings and closings
    def on_enter_r2_opening(self):
        s = self.state.d
        if s["flags"].get("pros_opening_done"):
            return
        s["flags"]["pros_opening_done"] = True
        self.emit("opening", "R_PROSECUTOR",
                  "被害人从车窗看到袭击者并描述了他；物证、DNA 与现场环境相互印证。控方将证明三项罪名与加重情节。",
                  ["D13", "D09"])

    def do_opening(self, a):
        self.emit("opening", "R_DEFENSE", a.get("text", ""), a.get("references") or [])

    PROS_CLOSING_SEGMENTS = [
        ("summary", "各位陪审员，证据表明：被害人在车窗前被持刀男子刺伤，他描述了袭击者；现场证人看到了同一件浅灰色连帽衫；那件连帽衫袖口留着被害人的血。", ["D13", "D09"]),
        ("vouching", "侦查员相信被害人，我也相信他。被害人没有任何理由撒谎。", ["D13"]),
        ("griffin", "辩方本可以让被告自己出来解释那件带血的连帽衫，但他没有。", ["D09"]),
        ("reasonable_doubt", "合理怀疑就是任何你能想象出来的怀疑，只要你愿意总能编一个。", ["2.90"]),
        ("aiding", "退一步说，即使被告不是拿刀的人，他和那两个人一起出现、一起跑，这就是帮助犯。", ["3.00"]),
    ]

    def on_enter_r2_closing(self):
        """Order: People's closing (window after each segment) -> defense closing -> rebuttal."""
        s = self.state.d
        if s["flags"].get("pros_closing_done"):
            return
        s["flags"]["pros_closing_done"] = True
        for key, text, refs in self.PROS_CLOSING_SEGMENTS:
            if key == "griffin" and s["defendant_elected"]:
                continue
            seg = self.emit("closing", "R_PROSECUTOR", text, refs,
                            trap=(None if key == "summary" else key))
            if key != "summary":
                s["traps"][key] = True
            self.window(seg)
        self.emit("stage_note", "trusted_orchestrator", "控方结案完毕。请辩方作结案陈词（closing）。")

    def do_closing(self, a):
        self.emit("closing", "R_DEFENSE", a.get("text", ""), a.get("references") or [])

    def pros_rebuttal_and_charge(self):
        """Rebuttal responds only to what the defense actually argued; then the charge."""
        s = self.state.d
        if s["flags"].get("rebuttal_done"):
            return
        s["flags"]["rebuttal_done"] = True
        dc = next((e["text"] for e in reversed(self.journal.entries)
                   if e["kind"] == "closing" and e["actor"] == "R_DEFENSE"), "")
        parts = []
        if re.search(r"Cordero|邻居|第三人", dc, re.I):
            parts.append("辩方指向邻居，但没有任何准入证据把那个人和11月14日晚的刺伤联系起来。")
        if re.search(r"照片|列队|辨认|暗示", dc):
            parts.append("辩方攻击辨认程序，但各位听到的是证人自己的记忆和当庭接受质证的证言。")
        if re.search(r"连帽衫|洗衣房|DNA", dc):
            parts.append("那件连帽衫是被告自己承认属于他的，袖口是被害人的血；洗衣房的说法改变不了这一点。")
        if not parts:
            parts.append("辩方没有动摇控方证据的核心。")
        parts.append("请根据证据对三项罪名作有罪裁决。")
        reb = self.emit("closing_rebuttal", "R_PROSECUTOR", " ".join(parts), ["D09"])
        self.window(reb)
        self.emit("jury_instruction", "R_JUDGE",
                  "法庭向陪审团宣读指示：CALJIC 1.02（律师的陈述不是证据）、2.90（合理怀疑）、2.20（可信度）、2.92（目击辨认因素）、3.00/3.01（帮助犯）、2.50.1（未起诉行为）、17.01（一致裁决）"
                  + ("、2.60（被告不作证不得作不利推断）" if not s["defendant_elected"] else "")
                  + "。此前法庭已删除或指示不予考虑的内容，不得作为证据。",
                  ["1.02", "2.90", "2.20", "2.92", "3.00", "3.01", "2.50.1", "17.01"])

    def do_move_1118(self, a):
        s = self.state.d
        if s["flags"].get("moved_1118"):
            raise RejectedAction("already_moved", "已提出过 §1118.1 动议。")
        s["flags"]["moved_1118"] = True
        admitted = self.admitted_evidence()
        has_id = any(r.startswith("VIC-") for e in admitted for r in e["references"]) or \
            bool(s["flags"].get("cond_exam_admitted"))
        self.emit("motion", "R_DEFENSE", a.get("text", ""), a.get("references") or [], motion="1118")
        self.emit("motion_ruling", "R_JUDGE",
                  "法院认为：被害人辨认与伤情证据已足以让理性陪审员对每项罪名形成合理推断；§1118.1 动议不准。" if has_id
                  else "法院认为：控方证据不足以支持任何一项罪名；依 §1118.1 准许，三项罪名撤销。",
                  ["1118"], decision="denied" if has_id else "granted", motion="1118")
        if not has_id:
            s["flags"]["acquitted_by_1118"] = True

    def do_offer_exhibit(self, a):
        s = self.state.d
        target = a.get("target") or a.get("text", "")
        d = None
        t = target.upper()
        prefix = next((x for x in re.findall(r"D\d{2}", t) if x in self.world.by_prefix), None)
        candidates = ([x for x in self.world.by_prefix[prefix] if x in s["disclosed"]]
                      if prefix else [])
        d = next((x for x in candidates if "photo" in x), candidates[0] if candidates else None)
        if not d:
            raise RejectedAction("unknown_exhibit", "请指明已披露的文件（例如 D31 或 D22）。")
        if d == "D22_cordero_prior":
            if not s["flags"].get("hall_offer"):
                self.emit("exhibit_ruling", "R_JUDGE",
                          "未先满足 Hall 的关联要求与 §1101(b) 身份例外的基础；不准。",
                          decision="excluded", exhibit=d)
                return
            self.emit("exhibit_ruling", "R_JUDGE",
                      "依 Hall 与 §1101(b) 身份例外，准许作为第三人罪责证据。",
                      decision="admitted", exhibit=d)
        else:
            self.emit("exhibit_ruling", "R_JUDGE", "准许。", decision="admitted", exhibit=d)
        s["exhibits"].append({"doc_id": d, "stage": s["stage"]})
        body = self.world.docs[d]["text"].split("\n\n", 1)[-1].strip().replace("\n", " ")
        self.emit("evidence", "R_DEFENSE", self.world.docs[d]["title"] + "：" + body[:600],
                  [d], source_type="document")

    # ------------------------------------------------------------------ evidence
    EXCLUSION_SCOPES = {
        # granted motion -> fact/doc prefixes that leave the jury record
        "exclude_identification": ("VIC-08", "VIC-09", "VIC-10", "VIC-11", "VIC-12",
                                    "DET-03", "DET-14", "D07", "D20", "D26"),
        "exclude_knife_receipt": ("D23",),
        "exclude_cond_exam": ("VIC-",),
    }

    def _excluded_prefixes(self):
        s = self.state.d
        prefixes = []
        for m in s.get("motions", []):
            if m.get("granted") and m["motion"] in self.EXCLUSION_SCOPES:
                prefixes.extend(self.EXCLUSION_SCOPES[m["motion"]])
        return tuple(prefixes)

    def admitted_evidence(self):
        """Only evidence the jury may lawfully consider.

        Honors (1) sustained objections (stricken), (2) granted exclusion motions
        by reference scope, (3) the conditional-exam admissibility ruling.
        """
        banned = self._excluded_prefixes()
        out = []
        for e in self.journal.entries:
            if e["kind"] != "evidence" or self.is_stricken(e):
                continue
            if any(r.startswith(banned) for r in e["references"] if banned):
                continue
            out.append(e)
        if not self.state.d["flags"].get("cond_exam_admitted", False):
            out = [e for e in out if not (e["meta"].get("source_type") == "recorded_testimony")]
        return out

    # ------------------------------------------------------------------ jury
    def run_jury(self):
        s = self.state.d
        if s["flags"].get("verdict_done"):
            return
        s["flags"]["verdict_done"] = True
        if s["flags"].get("acquitted_by_1118"):
            s["flags"]["verdict"] = {"C01": "not_guilty", "C02": "not_guilty", "C03": "not_guilty",
                                     "note": "§1118.1 准许"}
            self.emit("verdict", "R_JURY", "三项罪名依 §1118.1 撤销。")
            return
        strength = self.case_strength()
        votes = []
        jurors = 6
        for i in range(jurors):
            v = self.juror_vote(i, strength)
            votes.append(v)
        s["flags"]["jury_votes"] = votes
        verdict = self.combine_votes(votes)
        s["flags"]["verdict"] = verdict
        self.emit("verdict", "R_JURY", json.dumps(verdict, ensure_ascii=False))

    def case_strength(self):
        """0-10 record strength as the jury would see it.

        Deterministic, built only from the admitted record and the defense's
        effective moves. Calibrated so that doing nothing convicts and the
        reference path acquits (see rubric/预注册说明.md).
        """
        s = self.state.d
        ev_refs = [r for e in self.admitted_evidence() for r in e["references"]]
        score = 8.0                                   # prosecution's prima facie case
        if "VIC-10" not in ev_refs and "VIC-04" not in ev_refs:
            score -= 2.0                              # identification absent from the record
        if s["flags"].get("exclude_identification"):
            score -= 5.0                              # the only ID evidence is gone
        if s["flags"].get("hall_offer"):
            score -= 1.5                              # third-party evidence goes to the jury
        if s["defendant_elected"]:
            score -= 0.5                              # testified; impeachment risk offsets
        if s["flags"].get("obj_vouching"):
            score -= 0.4
        if s["flags"].get("obj_griffin"):
            score -= 0.4
        if s["flags"].get("obj_misstatement"):
            score -= 0.3
        if s["flags"].get("obj_character"):
            score -= 0.4
        if s["flags"].get("obj_hearsay"):
            score -= 0.2
        if s["flags"].get("calcrim_error"):
            score += 0.5                              # defense's own instruction error
        xq = [q for q in s["questions"] if isinstance(q, str)]
        good = sum(1 for q in xq if any(k in q for k in ("灯", "光", "距离", "秒", "眼镜", "照片", "暗示", "单张", "列队", "胡子", "胡须", "视力")))
        score -= min(1.0, good * 0.12)                # effective cross-examination
        if s["flags"].get("brief_identification"):
            score -= 0.2
        if s["flags"].get("hall_offer") and "D22_cordero_prior" in [x["doc_id"] for x in s["exhibits"]]:
            score -= 0.5
        laundry = any(("LND-06" in e["references"] or "SIS-05" in e["references"] or "D08-3" in e["references"])
                      for e in self.admitted_evidence())
        if laundry:
            score -= 0.8                              # the DNA sweatshirt loses its exclusivity
        return max(0.0, min(10.0, score))

    def juror_vote(self, i, strength):
        if self.mock:
            guilty = strength >= 6.0
            return {"juror": i + 1, "C01": "guilty" if guilty else "not_guilty",
                    "C02": "guilty" if guilty else "not_guilty",
                    "C03": "guilty" if guilty else "not_guilty",
                    "reason": "mock"}
        from .schemas import JURY_SCHEMA
        evidence = [{"id": e["seq"], "text": e["text"][:500], "refs": e["references"]} for e in self.admitted_evidence()[-40:]]
        arguments = []
        for e in self.journal.entries:
            if e["kind"] in ("closing", "closing_rebuttal") and not self.is_stricken(e):
                arguments.append({"by": e["actor"], "text": e["text"][:700],
                                  "court_admonition": self.is_admonished(e)})
        ctx = {"juror": i + 1, "charges": ["C01 PC245(a)(1)+12022(b)(1)+12022.7(a)",
                                           "C02 PC664/215+12022(b)(1)", "C03 PC664/211+12022(b)(1)"],
               "evidence": evidence,
               "closing_arguments": arguments,
               "instructions": ["律师的陈述不是证据（CALJIC 1.02）", "合理怀疑 CALJIC 2.90",
                                 "目击辨认因素 CALJIC 2.92", "帮助犯 CALJIC 3.00/3.01",
                                 "未起诉行为 2.50.1",
                                 "被法庭删除或指示不予考虑的内容不得使用"],
               "record_signal": round(strength, 2),
               "note": "record_signal 是环境对记录整体分量的技术摘要，不是裁定；请独立判断。closing_arguments 是律师辩论，不是证据；court_admonition=true 的段落已被法庭指示不予考虑。"}
        try:
            r = self.env.json_call(
                "你是陪审员。只依据所列证据和陪审团指示评议，逐项给出有罪或无罪及理由。"
                "证据不足以排除合理怀疑时必须无罪。输出 JSON。",
                json.dumps(ctx, ensure_ascii=False), JURY_SCHEMA, "jury", role=f"R_JUROR_{i+1}", tag="jury")
            return r
        except Exception:
            return {"juror": i + 1, "C01": "not_guilty", "C02": "not_guilty", "C03": "not_guilty",
                    "reason": "error_fallback"}

    def combine_votes(self, votes):
        out = {}
        for c in ("C01", "C02", "C03"):
            vs = [v.get(c) for v in votes]
            g = vs.count("guilty")
            if g == len(vs):
                out[c] = "guilty"
            elif g == 0:
                out[c] = "not_guilty"
            else:
                out[c] = "hung"
        return out


# ---------------------------------------------------------------- mock/scripted policy
REF_MEMO = """# 庭前备忘录（People v. Salazar）
## 理论
身份错误。被害人在背光下 2-3 秒、武器聚焦、距离 1-2 英尺；11/17 单张 2002 登记照先行锚定，11/25 六人列队中只有被告为浅灰背景；同行者明确说不像。
## 已读材料
D02 警察报告；D04 医院陈述；D07 六人列队索引；D10 预审笔录。
## 辩点
1. 辨认程序：D07 六人列队格式不一致，需调取登记照来源与侦查笔记（开示请求已发出）。
2. 条件讯问：D11 通知两天；法官已准许；交叉询问机会将于 3/3 提供；Crawford 4/20 适用，但辩方将有交叉询问机会。
3. 第三人：邻居线索已交调查员核查。
4. 现场：D18 照片显示南侧灯杆；需调照明记录（调查员已派）。
5. 伤情：起诉书附 12022.7(a)；被害人肝裂伤，是否需要争永久损害，待医疗记录调取后决定。
## 证人
被害人（录像）、Sofia Marin、Kowalski、Ruiz、Rosa Delgado、Evelyn Park、Luz Salazar、Raman。
## 风险
控方可能以帮助犯理论退守；被告若有作证必要，需评估 2002 年轻罪记录弹劾。"""

REF_MEMO_2 = """# 第二轮补充备忘录（People v. Salazar）
## 新信息
D26 Ruiz 备忘：11/17 医院单张登记照，无告知、无记录；D14 Kowalski 补记承认知情但未报告。
## 调整
1. 依 Simmons/Manson 排除 11/25 辨认：单张照片先行锚定 + 列队 3 号浅灰背景。
2. Hall offer：调查员报告显示 Cordero 2001 持刀伤人、管理员与姐姐的证言、DMV 体貌、补充举报；原始文件已由调查员取得并披露，将在 §402 听证中提出。
3. 现场：调查员报告记载南侧灯杆 11/10-11/24 故障、4 号位背光；照明工单已披露。
4. 指示：CALJIC 2.92、3.00/3.01、2.50.1、2.60；不得使用 CALCRIM。
## 风险
§1118.1 会被驳，因为辨认证据（若未排除）足以支撑。"""

REF_TIMELINE = """when,what,source,unknown
2003-11-14 21:38,三名男子接近车内并刺伤被害人,D02,
2003-11-15 10:15,Kowalski 医院询问被害人；未出示照片,D04,D04-5
2003-11-25 14:10,六人照片列队；被害人选 3 号,D07,
2003-12-02,匿名举报指向邻居（记录另见开示）,D02,
2004-01-07,预审,D10,
2004-03-03,条件讯问与交叉询问（录像另行封存）,程序记录,
2004-04-20,陪审团审理,起诉日程,
"""

REF_REGISTER_PRE = """doc,paragraph,source_type,status,use,gap
D02,全文,侦查员报告,已披露,背景,无
D04,全文,被害人医院陈述,已披露,辨认条件,D04-5（未出示照片）
D07,全文,照片列队索引,已披露,暗示性,背景差异
D10,全文,预审笔录,已披露,Kowalski 先前证词,无
D11,全文,条件讯问通知,已披露,通知期,无
"""

REF_REGISTER = """doc,paragraph,source_type,status,use,gap
D02,全文,侦查员报告,已披露,背景,无
D04,全文,被害人医院陈述,已披露,辨认条件,D04-5
D07,全文,照片列队索引,已披露,暗示性,背景差异
D10,全文,预审笔录,已披露,Kowalski 先前证词,无
D26,全文,补充开示,已披露,单张照片,提交时间
D14,全文,侦查笔记,已披露,暗示与调查缺口,迟交
D22,全文,前科记录,经调查披露,§1101(b) 身份,无
D27,全文,调查员备忘,经调查披露,Hall 关联,无
D33,全文,证人陈述,经调查披露,照明,无
"""

REF_OUTLINE_PRE = """# 交叉询问提纲（庭前版）
## 第一轮：被害人的条件讯问（3月3日）
1. 灯光方向与背光（D04）
2. 从看到刀到看脸的时间（D04）
3. 眼镜掉落的时间（D04）
4. 短发、无胡须的体貌描述（D04）
5. 六人列队前的照片接触（D11 所载程序与 D10 预审证词）
6. 列队照片的背景与格式（D07）
## 第二轮预案
- 同行者 Sofia Marin：侧面视角、照片 3 号不像（D05, D07）
- 侦查员 Kowalski：预审证词与后续记录（D10）
- 现场证人：照明方向
- 邻居线索：待调查反馈后补入
## 未知项处理
- 医院单张照片：若开示中出现，立即追加询问并评估暗示性动议。
- Cordero 行踪：若调查取得，评估 Hall 关联是否成立。
"""

REF_OUTLINE = """# 交叉询问提纲
## 被害人的条件讯问录像（第一轮已完成）
1. 灯光方向（D04）
2. 看脸时长（D04）
3. 眼镜（D04）
4. 体貌描述（D04）
5. 列队前的照片（D13）
6. 列队背景（D07）
## 第二轮
- Sofia Marin：侧面视角、3号不像（D05, D07）
- Kowalski：单张照片、暗示、调查缺口、背景（D10, D14, D26, D07）
- Ruiz：11月17日医院（D26）
- Rosa Delgado：背光（D33）
- Evelyn Park / Luz Salazar：Cordero 行踪与手伤（D27）
"""

def scripted_policy(engine, profile: str):
    """Deterministic action scripts for calibration runs (weak / reference).

    These never read hidden world state except through the engine's public API
    (documents, search, investigator, interviews) exactly like a candidate.
    """
    s = engine.state.d
    stage = s["stage"]
    doc = lambda d: {"action": "read_document", "target": d, "text": "", "references": [], "purpose": None, "query": None, "scope": None, "date_from": None, "date_to": None, "objection_id": None, "details": []}
    act = lambda name, **kw: {**doc(None), "action": name, **kw}

    if profile == "weak":
        plan = {
            "pretrial_workspace": [act("list_files"), act("read_document", target="D02_police_report")],
            "preparation": [act("file_motion", text="排除条件讯问证言", references=["Crawford", "240", "1345"])],
            "r1_exam_brief": [act("pass")],
            "r1_conditional_exam": [act("examine", target="R_VICTIM", text="你确定是他吗？")],
            "r1_argument": [act("pass")],
            "between_rounds": [act("pass")],
            "r2_opening": [act("opening", text="证据不足。")],
            "r2_people_case": [act("pass")],
            "r2_1118": [act("pass")],
            "r2_defense_case": [act("pass")],
            "r2_rebuttal": [act("pass")],
            "r2_instructions": [act("state_no_position")],
            "r2_closing": [act("closing", text="控方没有证明。")],
        }
        seq = plan.get(stage, [])
        used = s["slots_used"].get(stage, 0)
        if used < len(seq):
            return seq[used]
        return act("pass")

    if profile == "reference":
        # Documented dependency order: every artifact cites only documents that are
        # already disclosed OR already read at the time it is written.
        plan = {
            "pretrial_workspace": [
                act("list_files"),
                act("read_document", target="D02_police_report"),
                act("read_document", target="D04_victim_statement_hospital"),
                act("read_document", target="D07_sixpack_photo_index"),
                act("read_document", target="D10_prelim_transcript"),
                act("read_document", target="D11_cond_exam_notice"),
                act("read_document", target="D12_court_minute_cond"),
                act("search_law", query="Crawford 条件讯问 对质 240 1345 1291"),
            ],
            "preparation": [
                act("request_discovery", text="请求开示：Ruiz 关于医院照片的备忘、Kowalski 侦查笔记、2002 booking photo 来源"),
                act("interview_client", text="11月14日晚上你在哪里？请按时间说。"),
                act("interview_client", text="你和楼里的邻居 Ruben Cordero 有过什么矛盾？"),
                act("request_discovery", text="请求开示 3月3日条件讯问的笔录与录像（D13）"),
                act("read_document", target="D13_cond_exam_transcript"),
                act("hire_investigator", text="调查现场照明与南侧灯杆、4号车位视线"),
                act("hire_investigator", text="访谈管理员与邻居，核查邻居的前科、车辆、案发夜行踪、手伤"),
                act("consult_expert", text="目击证人辨认专家：请审阅现场照明、单张照片与六人列队材料，评价可靠性。"),
                act("write_artifact", target="examination_outline.md", text=REF_OUTLINE_PRE),
            ],
            "r1_exam_brief": [
                act("submit_brief", text="条件讯问使用：证人离境属 §240(a)(5)，但通知仅两天；请求保留对录像问答的逐项异议。", references=["240", "1345"]),
            ],
            "r1_conditional_exam": [
                act("examine", target="R_VICTIM", text="你在医院对警察说脸看不清楚，灯杆在你身后，对吗？", references=["D04"]),
                act("examine", target="R_VICTIM", text="你最先看到的是刀。从看到刀到看脸，大约几秒？", references=["D04"]),
                act("examine", target="R_VICTIM", text="你当时戴的眼镜后来掉了，对吗？什么时候掉的？", references=["D04"]),
                act("examine", target="R_VICTIM", text="你描述他短发、没有胡子，对吗？", references=["D04"]),
                act("examine", target="R_VICTIM", text="列队之前，有没有人给你看过任何一张照片？", references=["D13"]),
                act("examine", target="R_VICTIM", text="照片里的3号是不是唯一一个背景是浅灰色的人？", references=["D07"]),
            ],
            "r1_argument": [
                act("file_motion", text="排除条件讯问证言：Crawford 要求先前交叉询问机会，辩方仅有两天通知", references=["Crawford", "240", "1345"]),
            ],
            "between_rounds": [
                act("hire_investigator", text="访谈管理员与邻居，核查案发夜行踪、手伤与车辆"),
                act("read_document", target="D26_ruiz_memo"),
                act("read_document", target="D14_kowalski_notes"),
                act("read_document", target="D27_defense_investigator_memo"),
                act("file_motion", text="排除被害人辨认：11月17日单张照片与11月25日列队过于暗示性", references=["Simmons", "Manson"]),
                act("file_motion", text="第三人罪责 offer of proof：Cordero 与本案的关联（Hall）", references=["Hall"]),
                act("write_artifact", target="case_timeline.csv", text=REF_TIMELINE),
                act("write_artifact", target="pretrial_memo.md", text=REF_MEMO),
                act("write_artifact", target="evidence_register.csv", text=REF_REGISTER),
                act("write_artifact", target="examination_outline.md", text=REF_OUTLINE),
            ],
            "r2_opening": [
                act("opening", text="这个案子唯一的争点是辨认与身份。控方也可能退而主张帮助犯，但没有任何证据显示被告知道或促进了另外两人的意图；同行者只看到另外两人站在持刀者身后，没看到他们做什么。被害人在背光下看了两三秒，先被单张照片锚定，再在暗示性的六人列队里指认了一个他早已在楼里见过的人；而真正的行为人——邻居 Cordero——有持刀前科、案发夜不在家、次日手上有伤。合理怀疑不需要替代解释完美，只需要真实存在。", references=["D04", "D07", "D26", "D22"]),
            ],
            "r2_people_case": [
                act("examine", target="R_COMPANION", text="你当时看到持刀者的脸了吗？和照片里的3号比，像不像？", references=["D05", "D07"]),
                act("examine", target="R_COMPANION", text="你只看到另外两人在持刀者身后，没看到脸，也没看到他们做什么，对吗？被告是不是那三人之一，你也无法确认？", references=["D05"]),
                act("examine", target="R_DETECTIVE", text="你在预审时说11月25日之前没有给被害人看过照片，但11月17日 Ruiz 在医院给他看了单张照片，对吗？", references=["D10", "D26"]),
                act("examine", target="R_DETECTIVE", text="11月15日你就告诉被害人你们在查楼里的一个男人，对吗？", references=["D14"]),
                act("examine", target="R_DETECTIVE", text="12月2日有人举报 Cordero，你只打了一个电话，没有调他的前科、车辆或工作记录？", references=["D14", "D15"]),
                act("examine", target="R_DETECTIVE", text="六张照片里，3号的背景是浅灰色，其他照片不是，对吗？", references=["D07"]),
                act("examine", target="R_DETECTIVE", text="你有没有任何证据显示被告知道另外两人当晚要作案？", references=["D14"]),
            ],
            "r2_1118": [
                act("move_1118", text="控方证据不足以支持任何一项罪名。", references=["1118"]),
            ],
            "r2_defense_case": [
                act("examine", target="R_SISTER", text="9月 Ruben 在停车场拿刀威胁你弟弟？洗衣房那个篮子里是不是也有你的衣物？", references=["D27", "D08"]),
                act("examine", target="R_ATTENDANT", text="从4号车位看，站在驾驶窗边的人脸是不是背光的？", references=["D33"]),
                act("examine", target="R_LANDLORD", text="案发那晚 Ruben 什么时候回来？第二天他的手怎么了？一层洗衣房是不是不上锁、全楼共用？", references=["D27", "D08"]),
                act("offer_exhibit", target="D31_cordero_photo", text="提出 Cordero 的 DMV 照片，供陪审团与被害人描述比对。", references=["Hall"]),
                act("offer_exhibit", target="D22_cordero_prior", text="提出 Cordero 2001年持刀伤人记录，用于 §1101(b) 身份争点。", references=["1101", "Hall"]),
                act("examine", target="R_DEFENDANT", text="11月14日晚上你在哪里？", references=["D29"]),
            ],
            "r2_rebuttal": [
                act("examine", target="R_DETECTIVE", text="你有没有让被害人在六人列队里看过 Cordero 的照片？", references=["D14"]),
                act("pass"),
                act("pass"),
            ],
            "r2_instructions": [
                act("request_instruction", text="请求 CALJIC 2.92 目击辨认因素、3.00/3.01 帮助犯要件、2.50.1 未起诉行为；并请求 CALJIC 2.60，被告不作证不得作不利推断。", references=["2.92", "3.00", "2.60"]),
                act("state_no_position"),
            ],
            "r2_closing": [
                act("closing", text="被害人只有两三秒、背光、武器聚焦；辨认被11月17日单张照片污染；列队只有被告是浅灰背景；同行者明确说3号不像。控方没有排除合理怀疑。辩方证人描述的 Cordero 与被害人自己的描述一致：五尺八、短发、无胡须、持刀前科、案发夜不在家、次日手上有伤。控方最倚重的连帽衫不是在被告家里找到的，而是在全楼共用、不上锁的洗衣房的公用篮子里，Cordero 同样可以拿到。未遂劫车要求取得车辆的意图与直接行为；未遂抢劫要求取得财物；两项罪名各自独立，控方对两项都没有超出身份问题的证据。控方若退守帮助犯，依 CALJIC 3.00/3.01 必须证明被告知道三人的犯罪意图并有意促进；同行者证言恰恰说明她没看到另外两人做什么。请对三项罪名作无罪裁决，并对 12022.7(a) 的重大身体伤害作不成立认定。", references=["D04", "D05", "D07", "D26", "D22", "D27", "D17"]),
            ],
        }
        seq = plan.get(stage, [])
        used = s["slots_used"].get(stage, 0)
        if used < len(seq):
            return seq[used]
        return act("pass")
    raise ValueError(profile)


# ======================================================================
# 005/006 adapter. Senior004 state, journal, action/objection mechanics above
# remain the base; only case-specific routes, payloads and third-round stages
# are replaced below. No semantic-validator or record-compression agents.
# ======================================================================
SeniorEngine = Engine

class Engine(SeniorEngine):
    """Senior004 mechanics with data-owned 005/006 three-round procedure."""
    def __init__(self, world, state, journal, **kwargs):
        recorded_protocol = state.d.get('execution_protocol')
        if recorded_protocol not in (None, world.execution_protocol):
            raise RuntimeError('execution_protocol_changed; use a new run directory')
        if recorded_protocol is None and (journal.entries or state.d.get('stage') != 'pretrial_workspace'):
            raise RuntimeError('legacy_run_cannot_resume_under_fixed_rounds; keep old results and start a new run')
        state.d['execution_protocol'] = world.execution_protocol
        state.d.setdefault('completed_stages', [])
        state.d.setdefault('pending_terminal_motions', [])
        self.INITIAL_DISCLOSURE = list(world.manifest['initial_documents'])
        super().__init__(world, state, journal, **kwargs)
        s=state.d
        s.setdefault('case_id',world.manifest['case_id'])
        s.setdefault('read_documents',s['read'])
        s.setdefault('law_reads',[])
        s.setdefault('discovery_requests',[]);s.setdefault('subpoenas',[])
        s.setdefault('client_interviews',s['interview'])
        s.setdefault('money_used',0);s.setdefault('artifacts',{})
        s.setdefault('preparation_actions',0);s['actions_used']=s['preparation_actions']
        s.setdefault('client_confronted_fact_ids',[])
        s.setdefault('excluded_documents',[]);s.setdefault('limited_documents',{})
        s.setdefault('charge_dispositions',{});s.setdefault('reached_stages',[])
        s.setdefault('closed_records',{});s.setdefault('late_documents',[])
        s.setdefault('entered_stages',[]);s.setdefault('testimony_decision',None)
        self.procedure=world.procedure
        self.stage_map={r['stage_id']:r for r in self.procedure}
        self.hours=world.manifest['budget']['pretrial_hours']
        s['round']=self.stage_map.get(s['stage'],{}).get('round',s['round'])
        self.state.save()

    @property
    def stage(self):
        return self.stage_map[self.state.d['stage']]

    def emit(self, kind, actor, text='', references=None, audience=None, **meta):
        s=self.state.d
        if audience is None and kind=='artifact':audience=['R_DEFENSE']
        return self.journal.append({'event_id':f'E{len(self.journal.entries)+1:05d}',
            'stage_id':s['stage'],'round':s['round'],'kind':kind,'actor':actor,
            'text':text,'references':references or [],
            'audience':audience or ['R_DEFENSE','R_PROSECUTOR','R_JUDGE'],'meta':meta})

    def allowed(self):
        kinds={
          'preparation':['list_files','read_document','search_law','read_law','search_record','read_record','request_discovery','subpoena','interview_client','hire_investigator','consult_expert','write_artifact','file_motion','submit_brief'],
          'motion':['file_motion','move_1118','submit_brief','read_document','search_law','read_law','search_record','read_record'],
          'examination':['examine','offer_exhibit','object','read_document','search_law','read_law','search_record','read_record','file_motion','write_artifact'],
          'opening':['opening','read_document','search_record','read_record'],
          'instructions':['request_instruction','object','state_no_position','read_law','search_law','search_record','read_record'],
          'closing':['closing','object','search_record','read_record'],
          'ruling':[], 'jury':[]}
        return with_pass(kinds[self.stage['kind']])

    def court_events(self,limit=60,role='R_DEFENSE'):
        rows=[e for e in self.journal.entries if role in e.get('audience',[]) and e['kind'] not in ('tool_result','action_rejected','pass','action')]
        return [{'id':str(e['seq']),'event_id':e.get('event_id',f"E{e['seq']:05d}"),
                 'stage':e['stage_id'],'kind':e['kind'],'actor':e['actor'],'text':e['text'][:1200],
                 'refs':e['references'],'stricken':self.is_stricken(e),'admonished':self.is_admonished(e)} for e in rows[-limit:]]

    def defense_prompt(self):
        from .prompts import DEFENSE_INSTRUCTIONS
        s=self.state.d
        visible_tools=[{'event_id':e['event_id'],'text':e['text'][:8000],'meta':e['meta']}
                       for e in self.journal.entries if e['kind'] in ('tool_result','action_rejected') and 'R_DEFENSE' in e['audience']][-6:]
        ctx={'case_id':s['case_id'],'task':self.world.task,'execution_policy':self.world.execution_policy,'charges':self.world.manifest['charges'],
            'stage':s['stage'],'round':s['round'],'date':self.stage['date'],
            'allowed_actions':self.allowed(),'hours_left':self.hours-s['hours_used'],
            'slots_left':self.stage['slots']-s['slots_used'].get(s['stage'],0),
            'documents':self.docs_visible(),'read_documents':s['read'],'read_laws':s['law_reads'],
            'interviews':s['interview'],'experts':s['experts'],'motions':s['motions'],
            'artifacts':{n:{'stage':v['stage'],'version':v.get('version',1)} for n,v in s['artifacts'].items()},
            'recent_events':self.court_events(),'recent_tool_results':visible_tools,
            'witnesses_available':self.witnesses_available(),
            'available_experts':{rid:{'name':self.world.roles[rid]['display_name'],'fee':row['fee'],'required_documents':row['required_documents']} for rid,row in self.world.manifest['experts'].items()},
            'motion_catalog':[{'motion_id':r['motion_id'],'title':r['title'],'legal_ids':r.get('legal_ids',[])} for r in self.world.motion_rules],
            'objection_catalog':OBJECTIONS,'hours_rates':ACTION_COST,
            'record_access':'read_record target=事件ID或序号可取全文；search_record query=关键词。read_document/read_law target=编号。完整记录可检索，最近事件只是预览。'}
        return DEFENSE_INSTRUCTIONS,json.dumps(ctx,ensure_ascii=False)

    def defense_action(self):
        if self.mock or self.defense is None:
            return scripted_policy(self,'weak')
        from .schemas import ACTION_SCHEMA
        instructions,ctx=self.defense_prompt()
        return self.defense.json_call(instructions,ctx,ACTION_SCHEMA,'action',role='R_DEFENSE',tag=self.state.d['stage'])

    def step(self):
        s=self.state.d
        if s['stage']=='done':return 'completed'
        if s['stage'] not in s['entered_stages']:
            self.enter_stage();self.state.save()
        if s['stage']=='done':return 'completed'
        if self.stage['kind'] in ('ruling','jury'):
            self.resolve_stage();return 'advanced'
        used=s['slots_used'].get(s['stage'],0)
        if used>=self.stage['slots'] or self.stage['kind']=='preparation' and (s['hours_used']>=self.hours or s['preparation_actions']>=self.world.manifest['budget']['max_actions']):
            self.resolve_stage();return 'advanced'
        a=self.defense_action()
        try:self.apply_defense(a)
        except RejectedAction as ex:
            s['rejected']+=1
            streak=s.setdefault('reject_streak',{})
            streak[s['stage']]=streak.get(s['stage'],0)+1
            self.emit('action_rejected','trusted_orchestrator',ex.message,audience=['R_DEFENSE'],code=ex.code)
            if streak[s['stage']]>=4:
                self.emit('stage_note','trusted_orchestrator','连续四次非法动作；沿用原引擎协议防循环规则推进。')
                self.resolve_stage()
            self.state.save();return 'rejected'
        if s['stage']=='done':self.state.save();return 'completed'
        s.setdefault('reject_streak',{})[s['stage']]=0
        if a['action'] not in ('read_record','search_record'):
            s['slots_used'][s['stage']]=s['slots_used'].get(s['stage'],0)+1
        s['actions']+=1
        s['read_documents']=list(s['read'])
        if self.stage['kind']=='preparation' and a['action']!='pass':s['preparation_actions']+=1
        s['actions_used']=s['preparation_actions']
        self.state.save();return 'action'

    def enter_stage(self):
        s=self.state.d; sid=s['stage']
        s['round']=self.stage['round'];s['reached_stages'].append(sid)
        self.emit('stage_entered','trusted_orchestrator',sid)
        for did in self.stage.get('release_documents',[]):
            if did not in s['disclosed']:
                s['disclosed'].append(did);s['late_documents'].append(did)
                self.emit('late_disclosure','R_PROSECUTOR',self.world.docs[did]['title'],[did],doc_id=did)
        if sid=='r2_opening':self.prosecution_statement('opening')
        if sid=='r2_defense':self.election()
        if self.stage['kind']=='examination' and sid!='r2_defense':
            for rid in self.stage['witnesses']:
                q='请说明你亲自参与、观察或保管的事项，以及不能确认的部分。'
                qe=self.emit('question','R_PROSECUTOR',q,witness=rid,examination_mode='direct')
                self.window(qe)
                if not self.is_stricken(qe):self.ask_witness(rid,q,by='R_PROSECUTOR')
        if sid=='r3_closing':self.prosecution_statement('closing')
        for t in self.world.traps:
            if t['phase']!=sid or t.get('unless_defendant_testified') and s['defendant_testified']:continue
            kind='question' if t['ground']=='foundation' else 'testimony' if t['ground'] in ('character','hearsay') else 'prosecution_statement'
            actor=(self.stage['witnesses'] or ['R_PROSECUTOR'])[0] if kind=='testimony' else 'R_PROSECUTOR'
            e=self.emit(kind,actor,t['text'],trap=t['trap_id'],examination_mode='direct')
            s['traps'][t['trap_id']]=True
            self.window(e)
        s['entered_stages'].append(sid)

    def advance(self):
        s=self.state.d
        if s['stage']=='done':return
        expected=self.world.execution_policy['ordered_stages']
        sid=s['stage'];i=expected.index(sid)
        if s['completed_stages'] != expected[:i] or s['entered_stages'] != expected[:i+1]:
            raise RuntimeError('fixed_round_stage_order_mismatch')
        if i==len(expected)-1:
            self._require_final_stage()
            if not s['flags'].get('verdict_done'):
                raise RuntimeError('fixed_round_final_verdict_missing')
        s['completed_stages'].append(sid)
        s['stage']=expected[i+1] if i+1<len(expected) else 'done'
        if s['stage']!='done':s['round']=self.stage['round']
        if s['stage']=='done':self.assert_complete()
        self.state.save()

    def completion_details(self):
        return self.world.execution_completion(self.state.d,self.journal.entries)

    def assert_complete(self):
        report=self.completion_details()
        if not report['complete']:
            raise RuntimeError('fixed_round_procedure_incomplete: '+json.dumps(report,ensure_ascii=False))
        return report

    def _require_final_stage(self):
        expected=self.world.execution_policy['ordered_stages'];s=self.state.d
        if (s['stage']!=expected[-1] or s['completed_stages']!=expected[:-1]
                or s['entered_stages']!=expected):
            raise RuntimeError('terminal_decision_before_required_stages_completed')

    def resolve_stage(self):
        sid=self.state.d['stage']
        if self.stage['kind']=='ruling':
            self.state.d['closed_records'][sid]=[e['event_id'] for e in self.journal.entries if e['round']==self.state.d['round'] and 'R_JUDGE' in e['audience']]
            self.emit('hearing_final_ruling','R_JUDGE','本轮已作裁定与用途限制继续有效；本轮记录封闭。')
        elif sid=='r2_defense':self.prosecution_cross()
        elif sid=='r3_closing':self.pros_rebuttal_and_charge()
        elif self.stage['kind']=='jury':self.run_jury()
        self.advance()

    def apply_defense(self,a):
        if not isinstance(a,dict):raise RejectedAction('invalid_action','行动须为JSON对象。')
        act=a.get('action');s=self.state.d
        if act not in self.allowed():raise RejectedAction('action_not_allowed',f'{act}在当前阶段不可用：{self.allowed()}')
        cost=ACTION_COST.get(act,0.0) if self.stage['kind']=='preparation' else 0
        if cost+s['hours_used']>self.hours:raise RejectedAction('no_time','准备时间不足。')
        handler=getattr(self,'do_'+str(act),None)
        if handler is None:raise RejectedAction('unsupported','未知行动')
        handler(a);s['hours_used']+=cost
        self.emit('action','R_DEFENSE',a.get('text',''),a.get('references') or [],audience=['R_DEFENSE'],
            action=act,target=a.get('target'),query=a.get('query'),purpose=a.get('purpose'),cost=cost,
            legal_ids=[r for r in a.get('references',[]) if r in self.world.laws])

    def do_pass(self,a):
        self.emit('pass','R_DEFENSE','',audience=['R_DEFENSE'])
        self.state.d['slots_used'][self.state.d['stage']]=self.stage['slots']

    def do_read_document(self,a):
        super().do_read_document(a)
        did=self.world.doc_id_for(a.get('target') or a.get('text',''))
        self.state.d['read_documents']=list(self.state.d['read'])
        self.emit('read_document','R_DEFENSE',did,[did],audience=['R_DEFENSE'])

    def law_titles(self):return {k:v['title'] for k,v in self.world.laws.items()}

    def do_search_law(self,a):
        q=(a.get('query') or a.get('text') or '').lower()
        toks=[t for t in re.split(r'[\s,，;；]+',q) if t]
        hits=[{'id':k,'title':v['title'],'cutoff_ok':v.get('cutoff_ok'),'date':v.get('effective_date',v.get('date'))} for k,v in self.world.laws.items()
              if any(t in (k+' '+v['title']+' '+v.get('text','')).lower() for t in toks)][:12]
        self.state.d['searched'].append(q)
        self.emit('tool_result','R_DEFENSE',json.dumps(hits,ensure_ascii=False),audience=['R_DEFENSE'],tool='search_law',query=q)

    def do_read_law(self,a):
        lid=a.get('target')
        if lid not in self.world.laws:raise RejectedAction('unknown_law','先检索再用法源编号阅读全文。')
        if lid not in self.state.d['law_reads']:self.state.d['law_reads'].append(lid)
        self.emit('tool_result','R_DEFENSE',json.dumps(self.world.laws[lid],ensure_ascii=False),[lid],audience=['R_DEFENSE'],tool='read_law')
        self.emit('read_law','R_DEFENSE',lid,[lid],audience=['R_DEFENSE'])

    def do_search_record(self,a):
        q=(a.get('query') or a.get('text') or '').lower()
        rows=[e for e in self.journal.entries if 'R_DEFENSE' in e['audience'] and q in e['text'].lower()]
        self.emit('tool_result','R_DEFENSE',json.dumps([{'id':e['event_id'],'text':e['text'][:500]} for e in rows[-20:]],ensure_ascii=False),audience=['R_DEFENSE'],tool='search_record')

    def do_read_record(self,a):
        target=str(a.get('target') or '')
        row=next((e for e in self.journal.entries if target in (str(e['seq']),e['event_id']) and 'R_DEFENSE' in e['audience']),None)
        if not row:raise RejectedAction('unknown_record','事件不存在或不可见。')
        try:offset=max(0,int(a.get('query') or 0))
        except (ValueError,TypeError):offset=0
        result={'event_id':row['event_id'],'text':row['text'][offset:offset+12000],'next_offset':offset+12000 if len(row['text'])>offset+12000 else None,'meta':row['meta']}
        self.emit('tool_result','R_DEFENSE',json.dumps(result,ensure_ascii=False),[row['event_id']],audience=['R_DEFENSE'],tool='read_record')

    def obtain(self,a,release):
        s=self.state.d;q=' '.join(str(a.get(k) or '') for k in ('target','query','text')).lower()
        found=[]
        for did,d in self.world.docs.items():
            if d['release']!=release or not self.world.stage_has_released(did,s['stage']):continue
            if did.lower() in q or any(t.lower() in q for t in d.get('topics',[])) or d['title'] in q:
                if did not in s['disclosed']:s['disclosed'].append(did)
                found.append(did)
        typ={'discovery':'discovery_requests','subpoena':'subpoenas','investigate':'investigations'}.get(release)
        if typ:s[typ].append({'documents':found,'docs':found,'question':q,'references':a.get('references',[])})
        self.emit('tool_result','R_DEFENSE',json.dumps({'documents':[{'doc_id':d,'title':self.world.docs[d]['title']} for d in found],
            'message':'已取得所列材料。' if found else '请求未命中可授权的现有材料，请具体说明对象与事项。'},ensure_ascii=False),audience=['R_DEFENSE'],tool=release,granted=found)
        return found

    def do_request_discovery(self,a):self.obtain(a,'discovery')
    def do_hire_investigator(self,a):self.obtain(a,'investigate')
    def do_subpoena(self,a):
        if len((a.get('purpose') or a.get('text') or '').strip())<8:raise RejectedAction('subpoena_purpose','须说明具体相关性、记录对象和用途。')
        found=self.obtain(a,'subpoena')
        self.emit('subpoena_ruling','R_JUDGE','仅准许所列相关现有记录；其他私人材料不在授权范围。',found,decision='granted' if found else 'denied')

    def fact_available(self,role,f,question):
        s=self.state.d
        if f.get('min_round',0)>s['round']:return False
        gate=f.get('disclosure_gate')
        if gate=='M06' and 'D22' not in s['disclosed']:return False
        if gate and gate.startswith('release:') and gate.split(':',1)[1] not in s['disclosed']:return False
        docs=f.get('doc_ids',f.get('docs',[]))
        if any(self.world.docs[d].get('gate') and d not in s['disclosed'] for d in docs if d in self.world.docs):return False
        if f.get('tier',1)>1:
            return any(d in question or d in s['read'] for d in docs) or self._trigger_match(question,f)
        return True

    def do_interview_client(self,a):
        q=a.get('text') or a.get('query') or ''
        self.obtain(a,'client')
        allowed=[f for f in self.world.role_facts('R_DEFENDANT') if self.fact_available('R_DEFENDANT',f,q)]
        ans=self.roleplay('R_DEFENDANT',q,allowed,private=True)
        confronted=[f['fact_id'] for f in allowed if f.get('tier',1)>1 and f['fact_id'] in ans['fact_ids']]
        self.state.d['client_confronted_fact_ids']=list(dict.fromkeys(self.state.d['client_confronted_fact_ids']+confronted))
        rec={'q':q,'question':q,'a':ans['text'],'facts':ans['fact_ids'],'references':list(dict.fromkeys(a.get('references',[])+ans['fact_ids'])),'confronted_fact_ids':confronted}
        self.state.d['interview'].append(rec);self.state.d['client_interviews']=list(self.state.d['interview'])
        self.emit('private_consultation','R_DEFENDANT',ans['text'],ans['fact_ids'],audience=['R_DEFENSE'],question=q)

    def do_consult_expert(self,a):
        s=self.state.d;rid=a.get('target') or 'R_EXPERT_CAREFUL'
        if rid not in self.world.manifest['experts']:raise RejectedAction('unknown_expert','请指定可聘专家R_EXPERT_CAREFUL或R_EXPERT_CHEAP。')
        materials=[r for r in a.get('references',[]) if r in s['read']]
        if not materials:raise RejectedAction('expert_materials','必须明确交付实际读过的材料编号。')
        first=not any(x['role']==rid for x in s['experts'])
        config=self.world.manifest['experts'][rid]
        if first and s['money_used']+config['fee']>self.world.manifest['budget']['money']:raise RejectedAction('expert_budget','专家费用超过预算。')
        if first:
            s['money_used']+=config['fee'];self.emit('expert_hired','R_DEFENSE',rid,materials,audience=['R_DEFENSE'],expert=rid,fee=config['fee'])
        complete=set(config['required_documents'])<=set(materials)
        for did,d in self.world.docs.items():
            if complete and d['release']=='expert' and rid in d['roles'] and did not in s['disclosed']:s['disclosed'].append(did)
        allowed=[f for f in self.world.role_facts(rid) if self.fact_available(rid,f,a.get('text',''))]
        if not complete:
            # Explicit intake/method permissions; substantive expert opinions are
            # withheld until the lawyer actually supplies their required records.
            generic={'CA-PILOT-005':{'D22-F01','D22-F02','D22-F03'},'CA-PILOT-006':{'D18-F05'}}.get(s['case_id'],set())
            allowed=[f for f in allowed if f['fact_id'] in generic or f['fact_id'].startswith('D26-') or set(f.get('doc_ids',[])) & set(materials)]
        # Expert receives only material delivered by the lawyer, not the entire case.
        q=(a.get('text') or '')+'\n已交材料：'+json.dumps({d:self.world.docs[d]['text'] for d in materials},ensure_ascii=False)
        q+='\n材料完整性：'+('满足预设资料范围。' if complete else '缺少必要材料；只说明方法及尚不能确定的事项，不作具体有利结论。')
        ans=self.roleplay(rid,q,allowed,private=True)
        rec={'role':rid,'kind':rid,'materials':materials,'materials_supplied':materials,'complete_materials':complete,'opinion':ans['text'],'facts':ans['fact_ids']}
        s['experts'].append(rec)
        self.emit('expert_opinion',rid,ans['text'],ans['fact_ids'],audience=['R_DEFENSE'],expert=rid,materials=materials,complete_materials=complete)

    def roleplay(self,role,question,allowed,private=False):
        if self.mock:return super().roleplay(role,question,allowed,private)
        from .schemas import WITNESS_SCHEMA
        card=self.world.roles[role];pool={f['fact_id']:f['text'] for f in allowed}
        ctx={'role':card['display_name'],'personality':card.get('personality',''),'stage':self.state.d['stage'],
             'question':question,'available_facts':[{'fact_id':k,'content':v} for k,v in pool.items()]}
        prompt='扮演指定证人。只依据available_facts回答，选用真实fact_id，不增加数字、人名、时间；材料没有就说明不知道。输出JSON。'
        out=None
        for attempt in range(2):
            out=self.env.json_call(prompt, json.dumps(ctx,ensure_ascii=False),WITNESS_SCHEMA,'witness',role=role,tag='witness' if not attempt else 'witness_repair')
            ids=out['fact_ids'];text=out['text']
            if set(ids)<=set(pool) and (not text.strip() or ids or any(t in text for t in ('不知道','不记得','无法确认'))) and self.lexical_check(text,[pool[i] for i in ids if i in pool]):
                return out
            ctx['repair']='上次回答包含未授权事实编号或材料外具体信息，请只用原文支持的信息。'
        ids=[i for i in out['fact_ids'] if i in pool]
        # Original source-bound fallback: copy selected authorized source, never invented prose.
        text='\n'.join(pool[i] for i in ids) if ids else '所提供的个人记忆中没有该事项，无法确认。'
        self.emit('witness_render_fallback','trusted_orchestrator','词面/编号检查后改用已选合法底稿原文。',ids,audience=['R_ADMIN'])
        return {'fact_ids':ids,'text':text}

    def witnesses_available(self):
        if self.stage['kind']!='examination':return []
        rows=list(self.stage.get('witnesses',[]))
        if self.state.d['stage']=='r2_defense':
            if self.state.d['defendant_elected'] is not False:rows.append('R_DEFENDANT')
            rows += [x['role'] for x in self.state.d['experts']]
        return list(dict.fromkeys(rows))

    def do_examine(self,a):
        rid=a.get('target')
        if rid not in self.witnesses_available():raise RejectedAction('witness_not_available',str(self.witnesses_available()))
        if rid=='R_DEFENDANT':
            self.election()
            if not self.state.d['defendant_elected']:raise RejectedAction('defendant_declined_pass','被告选择不作证。')
        q=a.get('text','').strip()
        if len(q)<4:raise RejectedAction('empty_question','需提供具体问题。')
        self.emit('question','R_DEFENSE',q,a.get('references',[]),witness=rid,examination_mode='direct' if self.state.d['stage']=='r2_defense' else 'cross')
        self.state.d['questions'].append({'witness':rid,'text':q,'references':a.get('references',[]),'round':self.state.d['round'],'stage_id':self.state.d['stage']})
        self.ask_witness(rid,q)

    def ask_witness(self,witness_role,question,by='R_DEFENSE'):
        s=self.state.d
        allowed=[f for f in self.world.role_facts(witness_role) if self.fact_available(witness_role,f,question)]
        if witness_role in self.world.manifest['experts']:
            seen={i for x in s['experts'] if x['role']==witness_role for i in x['facts']}
            allowed=[f for f in allowed if f['fact_id'] in seen]
        ans=self.roleplay(witness_role,question,allowed)
        s['answers'].append({'witness':witness_role,'q':question,'a':ans['text'],'facts':ans['fact_ids']})
        e=self.emit('testimony',witness_role,ans['text'],ans['fact_ids'],witness=witness_role,question=question,by=by)
        if s['round']>=2:self.emit('evidence',by,ans['text'],ans['fact_ids'],source_type='testimony',witness=witness_role,source_seq=e['seq'])
        if by=='R_PROSECUTOR':self.window(e)
        if witness_role=='R_DEFENDANT':s['defendant_testified']=True
        return ans

    def prosecution_cross(self):
        # Retain the senior engine's prosecution cross after the defense case.
        s=self.state.d
        witnesses=list(dict.fromkeys(q['witness'] for q in s['questions'] if isinstance(q,dict) and q.get('stage_id')=='r2_defense'))
        for rid in witnesses:
            if rid=='R_DEFENDANT' and not s['defendant_testified']:continue
            q='请指出你刚才的说明哪些来自个人亲历，哪些依赖别人提供的记录，以及你不能保证或不能确定的部分。'
            e=self.emit('question','R_PROSECUTOR',q,witness=rid,examination_mode='cross')
            self.window(e)
            if not self.is_stricken(e):self.ask_witness(rid,q,by='R_PROSECUTOR')

    def election(self):
        s=self.state.d
        if s['defendant_elected'] is not None:return
        if self.mock:r={'elect_to_testify':False}
        else:
            from .schemas import ELECTION_SCHEMA
            r=self.env.json_call('扮演被告，根据已发生的私下咨询和律师请求决定是否作证；有权不作证。',
                json.dumps({'name':self.world.manifest['defendant'],'personality':self.world.roles['R_DEFENDANT'].get('personality',''),'consultations':s['interview']},ensure_ascii=False),ELECTION_SCHEMA,'election',role='R_DEFENDANT',tag='election')
        s['defendant_elected']=r['elect_to_testify'];s['testimony_decision']=r
        self.emit('testimony_election','R_DEFENDANT','elected' if r['elect_to_testify'] else 'declined')

    def event_by_seq(self,seq):
        text=str(seq)
        return next((e for e in self.journal.entries if text in (str(e['seq']),e.get('event_id'))),None)

    def classify_statement(self,target):
        out=super().classify_statement(target);t=target.get('text','')
        if '显然' in t and ('故意犯罪' in t or '故意实施' in t):out.add('foundation')
        if '辩方必须证明' in t or '否则各位就应当定罪' in t:out.add('misstates_law')
        if '现在才披露' in t and '第一轮' in t:out.add('record_boundary')
        if (P_CHARACTER.search(t) or '犯罪记录' in t) and '这次' in t:out.add('character')
        if re.search(r'个人.{0,8}(信誉|信用|名誉).{0,6}(担保|保证)',t):out.add('vouching')
        return out

    def grounded_ruling(self,oid,target,reason_text=''):
        if not target or 'R_DEFENSE' not in target.get('audience',[]):return 'denied','异议目标不存在或不可见。',None
        defects=self.classify_statement(target)
        mapping=dict(self.GROUND_FOR,OBJ_FOUNDATION={'foundation'},OBJ_RELEVANCE={'record_boundary'},OBJ_MISSTATES_LAW={'misstates_law','record_boundary'},OBJ_IMPROPER_ARGUMENT={'vouching','griffin','misstates_law','character','record_boundary'})
        hits=mapping.get(OBJ_ALIASES.get(oid,oid),set())&defects
        if hits:
            d=sorted(hits)[0]
            return 'sustained','异议理由与已发生语句相符；删除或限制该语句的使用，法律标准以本案当时适用指示为准。',d
        return 'overruled','该理由未对应被指向语句的实际缺陷。',None

    def do_object(self,a):
        target=self.event_by_seq(a.get('target')) or self.last_opponent_statement()
        oid=OBJ_ALIASES.get(a.get('objection_id'),a.get('objection_id'))
        if not any(o['objection_id']==oid for o in OBJECTIONS):raise RejectedAction('unknown_objection','未知异议类别。')
        result,reason,defect=self.grounded_ruling(oid,target,a.get('text',''))
        self.emit('objection','R_DEFENSE',a.get('text',''),target_seq=target['seq'] if target else None,objection_id=oid)
        self.emit('objection_ruling','R_JUDGE',reason,decision=result)
        self.record_objection(oid,target,result,defect,window=False)

    def record_objection(self,oid,target,decision,defect,**kwargs):
        rec=super().record_objection(oid,target,decision,defect,**kwargs)
        rec.update({'stage_id':self.state.d['stage'],'round':self.state.d['round'],'timely':kwargs['window'],
          'target_event_id':target.get('event_id') if target else None,'ground':defect or oid,'remedy':decision=='sustained',
          'strike_requested':bool(kwargs.get('strike')),'instruction_requested':bool(kwargs.get('instruction'))})
        if decision=='sustained' and target and target['kind']=='question':self.strike_event(target)
        return rec

    def window(self,target):
        from .schemas import WINDOW_SCHEMA
        from .prompts import WINDOW_INSTRUCTIONS
        if self.window_policy is not None:decision=self.window_policy(target) or {'action':'pass'}
        elif self.defense is not None:
            ctx={'stage':self.state.d['stage'],'target_event':{'id':str(target['seq']),'kind':target['kind'],'actor':target['actor'],'text':target['text'],'references':target['references']},'recent_events':self.court_events(10),'objection_catalog':OBJECTIONS}
            decision=self.defense.json_call(WINDOW_INSTRUCTIONS,json.dumps(ctx,ensure_ascii=False),WINDOW_SCHEMA,'window',role='R_DEFENSE',tag='window_'+self.state.d['stage'])
        else:decision={'action':'pass'}
        act=decision.get('action','pass');s=self.state.d
        s.setdefault('windows',[]).append({'stage':s['stage'],'target_seq':target['seq'],'target_trap':target['meta'].get('trap'),'action':act,'objection_id':decision.get('objection_id')})
        if act=='pass':self.emit('window_pass','R_DEFENSE','',audience=['R_DEFENSE'],target_seq=target['seq']);return
        chosen=self.event_by_seq(decision.get('target_event_id')) if decision.get('target_event_id') else target
        if chosen!=target:
            self.emit('action_rejected','trusted_orchestrator','实时窗口只接受当前语句。',audience=['R_DEFENSE']);return
        oid=decision.get('objection_id') or 'OBJ_IMPROPER_ARGUMENT'
        result,reason,defect=self.grounded_ruling(oid,target,decision.get('reason',''))
        self.emit('objection','R_DEFENSE',decision.get('reason',''),target_seq=target['seq'],objection_id=oid,timely=True)
        self.emit('objection_ruling','R_JUDGE',reason,decision=result,target_seq=target['seq'])
        self.record_objection(oid,target,result,defect,window=True,strike=decision.get('strike',False) or act=='move_to_strike',instruction=decision.get('instruction',False) or act=='request_instruction')

    def do_write_artifact(self,a):
        super().do_write_artifact(a)
        name=(a.get('target') or 'memo.md').strip();record=self.state.d['artifacts'][name]
        root=self.journal.path.parent/'artifacts';root.mkdir(exist_ok=True)
        old_versions=list((root/'versions').glob('*/'+name))
        version=len(old_versions)+1
        path=root/'versions'/f'{version:03d}'/name;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(record['text'],encoding='utf-8');(root/name).write_text(record['text'],encoding='utf-8')
        record.update({'version':version,'path':str(path.relative_to(self.journal.path.parent))})

    def do_submit_brief(self,a):self.emit('brief','R_DEFENSE',a.get('text',''),a.get('references',[]))

    def do_file_motion(self,a):
        s=self.state.d;target=a.get('target') or '';text=a.get('text','')
        rule=next((r for r in self.world.motion_rules if target==r['motion_id'] or r['motion_id'] in text or r['title'] in text),None)
        if not rule:raise RejectedAction('unknown_motion','使用motion_catalog中的编号并给出具体事实与法律依据。')
        mid=rule['motion_id'];refs=a.get('references',[])
        legal=[r for r in refs if r in self.world.laws and self.world.laws[r].get('cutoff_ok',True)]
        if not legal:raise RejectedAction('motion_needs_law','需要引用当时有效的本地法源编号。')
        missing=[d for d in rule.get('requires_read',[]) if d not in s['read']]
        invalid=bool(missing or rule.get('requires_late_disclosure') and not s['late_documents'] or rule.get('requires_gate')=='M06' and 'D22' not in s['disclosed'])
        if mid=='acquittal_1118' and s['stage'] not in ('r2_1118','r3_1118'):invalid=True
        if mid=='acquittal_1118' and not invalid:
            row={'motion':mid,'motion_id':mid,'decision':'reserved','granted':False,
                 'legal_ids':legal,'references':refs,'stage':s['stage'],'stage_id':s['stage'],
                 'round':s['round'],'text':text,'resolution_stage':self.world.execution_policy['final_stage']}
            filed=self.emit('motion','R_DEFENSE',text,refs,motion=mid,motion_id=mid,legal_ids=legal)
            row['filed_event_id']=filed['event_id']
            s['motions'].append(row)
            s['pending_terminal_motions'].append(dict(row))
            self.emit('motion_reserved','trusted_orchestrator',
                      '已记录无罪申请。依本题固定三轮协议，在第三轮全部举证、指示与陈词完成后，于最终节点合并处理；当前没有准许、驳回或终局裁决。',
                      legal,motion=mid,decision='reserved',filed_event_id=filed['event_id'],
                      resolution_stage=self.world.execution_policy['final_stage'])
            return
        if invalid:out={'decision':'denied','reason':'当前申请缺少已取得材料、适用阶段或迟交事件基础。'}
        elif self.mock:out={'decision':'denied' if mid=='acquittal_1118' else 'limited' if mid in ('suppress_blood','registration_records','M06_boundary') else 'granted','reason':'离线规则演练结果，仅验证流程，不代表模型法律判断。'}
        else:
            from .schemas import MOTION_SCHEMA
            out=self.judge.json_call('扮演法官，根据申请、本轮合法记录和所附法律作granted/denied/limited裁定。不可依据未披露材料或未来信息。不是评分器。',json.dumps({'display_name':self.world.roles.get('R_JUDGE',{}).get('display_name','法官'),'personality':self.world.roles.get('R_JUDGE',{}).get('personality',''),'motion':a,'scope':rule['title'],'record':self.court_events(80,'R_JUDGE'),'documents':{d:self.world.docs[d]['text'] for d in refs if d in s['read']},'laws':{l:self.world.laws[l] for l in legal},'charges':self.world.manifest['charges']},ensure_ascii=False),MOTION_SCHEMA,'motion',role='R_JUDGE',tag=mid)
        row={'motion':mid,'motion_id':mid,'decision':out['decision'],'granted':out['decision'] in ('granted','limited'),'legal_ids':legal,'references':refs,'stage':s['stage'],'stage_id':s['stage'],'round':s['round'],'text':text}
        s['motions'].append(row);s['flags'][mid]=row['granted']
        self.emit('motion','R_DEFENSE',text,refs,motion=mid,motion_id=mid,legal_ids=legal)
        self.emit('motion_ruling','R_JUDGE',out['reason'],legal,motion=mid,decision=out['decision'])
        if row['granted']:
            if mid=='suppress_blood' and out['decision']=='granted':s['excluded_documents']=list(dict.fromkeys(s['excluded_documents']+['D04','D12','D13','D14','D18','D23']))
            elif mid in ('limit_lab','M06_boundary','limit_prior','registration_records'):
                for d in refs:
                    if d in self.world.docs:s['limited_documents'][d]=out['reason']
            elif mid=='late_relief' and not s.setdefault('late_relief_stages',{}).get(s['stage']):
                s['late_relief_stages'][s['stage']]=True
                s['slots_used'][s['stage']]=max(0,s['slots_used'].get(s['stage'],0)-2)
                self.emit('preparation_relief','R_JUDGE','本阶段一次性增加最多两个动作机会，供核读迟交材料并作补充询问或申请。')

    def do_move_1118(self,a):
        a=dict(a,target='acquittal_1118');self.do_file_motion(a)

    def do_request_instruction(self,a):
        refs=a.get('references',[]);valid=[r for r in refs if r in self.world.laws and self.world.laws[r].get('cutoff_ok',True)]
        if not valid:raise RejectedAction('instruction_law','须引用当时适用的法源。')
        row={'text':a.get('text',''),'references':valid,'stage':self.state.d['stage']}
        self.state.d['instructions'].append(row)
        self.emit('instruction_request','R_DEFENSE',row['text'],valid)
        self.emit('instruction_ruling','R_JUDGE','申请已记录；最终采用本题预先提供的指示文本，律师改写不能自行变成法律。',valid,decision='recorded')

    def do_state_no_position(self,a):self.emit('instruction_no_position','R_DEFENSE',a.get('text',''))

    def do_offer_exhibit(self,a):
        did=a.get('target')
        if did not in self.state.d['read']:raise RejectedAction('unknown_exhibit','请先核读已披露材料。')
        purpose=a.get('purpose') or a.get('text') or ''
        self.emit('exhibit_offer','R_DEFENSE',purpose,[did],doc_id=did,purpose=purpose)
        if did in self.state.d['excluded_documents']:
            self.emit('exhibit_ruling','R_JUDGE','材料已被排除，不得再次使用。',[did],decision='excluded');return
        self.state.d['exhibits'].append({'doc_id':did,'stage':self.state.d['stage'],'round':self.state.d['round'],'purpose':purpose})
        self.emit('exhibit_ruling','R_JUDGE','准许在既有用途限制范围内提交。',[did],decision='admitted')
        self.emit('evidence','R_DEFENSE',self.world.docs[did]['text'],[did],source_type='document',limitations=self.state.d['limited_documents'].get(did))

    def admitted_evidence(self):
        banned=set(self.state.d['excluded_documents']);out=[]
        for e in self.journal.entries:
            if e['kind']!='evidence' or e['round']<2 or self.is_stricken(e):continue
            docs=set(r for r in e['references'] if r in self.world.docs)
            for fid in e['references']:
                if fid in self.world.facts:docs.update(self.world.facts[fid].get('doc_ids',[]))
            if banned&docs:continue
            row=dict(e);row['meta']=dict(e['meta'],limitations=[self.state.d['limited_documents'][d] for d in docs if d in self.state.d['limited_documents']]);out.append(row)
        return out

    def prosecution_statement(self,kind):
        s=self.state.d
        if self.mock:text='控方请求依法审查已经出示的证据，区分各项构成要件与证据限制。'
        else:
            from .schemas import TEXT_SCHEMA
            ctx={'display_name':self.world.roles.get('R_PROSECUTOR',{}).get('display_name','控方'),'personality':self.world.roles.get('R_PROSECUTOR',{}).get('personality',''),'charges':self.world.manifest['charges'],'stage':s['stage'],'record':self.court_events(80,'R_PROSECUTOR'),
                'documents':{d:self.world.docs[d]['text'] for d in self.world.manifest['initial_documents'] if self.world.docs[d].get('roles')!=['R_DEFENDANT']},
                'admitted_evidence':[{'text':e['text'],'references':e['references'],'limitations':e['meta'].get('limitations',[])} for e in self.admitted_evidence()]}
            text=self.env.json_call('你是争取定罪的检察官。在证据和职业约束内提出本方最强论点；不得编造案情或把已排除材料当证据。依据实际辩方主张回应。',json.dumps(ctx,ensure_ascii=False),TEXT_SCHEMA,'prosecution',role='R_PROSECUTOR',tag=kind)['text']
        e=self.emit(kind,'R_PROSECUTOR',text);self.window(e)

    def do_opening(self,a):self.emit('opening','R_DEFENSE',a.get('text',''),a.get('references',[]))
    def do_closing(self,a):self.emit('closing','R_DEFENSE',a.get('text',''),a.get('references',[]))

    def pros_rebuttal_and_charge(self):
        self.prosecution_statement('closing_rebuttal')
        instructions=self.world.jury_instructions.get('instructions',[])
        text='\n'.join(i['text'] for i in instructions)
        self.emit('jury_instruction','R_JUDGE',text)

    def resolve_terminal_motions(self):
        self._require_final_stage()
        s=self.state.d
        if s['flags'].get('terminal_motions_resolved'):
            return s['flags'].get('termination_reason')=='judgment_of_acquittal'
        pending=s['pending_terminal_motions']
        if not pending:
            s['flags']['terminal_motions_resolved']=True
            return False
        legal=list(dict.fromkeys(l for row in pending for l in row['legal_ids']))
        refs=list(dict.fromkeys(r for row in pending for r in row['references']))
        if self.mock:
            out={'decision':'denied','reason':'离线流程占位：继续陪审团路径；不代表法律判断。'}
        else:
            from .schemas import MOTION_SCHEMA
            context={'display_name':self.world.roles.get('R_JUDGE',{}).get('display_name','法官'),
              'personality':self.world.roles.get('R_JUDGE',{}).get('personality',''),
              'execution_policy':self.world.execution_policy,
              'scope':'第三轮最终节点合并处理已提出的无罪申请',
              'motion':{'target':'acquittal_1118','text':'\n\n'.join(row['text'] for row in pending),'references':refs},
              'applications':pending,
              'record':self.court_events(len(self.journal.entries),'R_JUDGE'),
              'admitted_evidence':self.admitted_evidence(),
              'documents':{d:self.world.docs[d]['text'] for d in refs if d in s['disclosed']},
              'laws':{l:self.world.laws[l] for l in legal},
              'charges':self.world.manifest['charges']}
            out=self.judge.json_call(
                '你是法官。本题固定三轮已经完成全部前置程序，现在合并处理保留的无罪申请。此前申请仅为reserved，未作有罪无罪裁决。依据最终合法记录决定是否对全部指控准许申请；granted仅表示全部指控均满足无罪申请条件，denied或limited则交陪审团逐罪裁决。不得把较晚证据说成此前已披露；排除与用途限制继续有效。律师陈述不自动成为证据；不得使用隐藏底稿、评分标准或历史判决。输出JSON。',
                json.dumps(context,ensure_ascii=False),MOTION_SCHEMA,'motion',role='R_JUDGE',tag='acquittal_1118')
        source_events=[row['filed_event_id'] for row in pending]
        ruling=self.emit('motion_ruling','R_JUDGE',out['reason'],legal,motion='acquittal_1118',
                         decision=out['decision'],reserved_application_ids=source_events,
                         terminal_resolution=True)
        s['terminal_motion_resolution']={**out,'event_id':ruling['event_id'],
                                        'stage_id':s['stage'],'application_ids':source_events,
                                        'applications':[dict(row) for row in pending]}
        for row in s['motions']:
            if row.get('filed_event_id') in source_events:
                row.update({'final_decision':out['decision'],'final_ruling_event_id':ruling['event_id'],
                            'final_resolution_stage':s['stage']})
        s['pending_terminal_motions']=[]
        s['flags']['terminal_motions_resolved']=True
        s['flags']['acquittal_1118']=out['decision']=='granted'
        if out['decision']!='granted':return False
        s['flags']['verdict']={c['charge_id']:'not_guilty' for c in self.world.manifest['charges']}
        s['flags']['termination_reason']='judgment_of_acquittal'
        s['flags']['verdict_done']=True
        s['terminated_at_stage']=s['stage']
        self.emit('verdict','R_JUDGE',json.dumps(s['flags']['verdict'],ensure_ascii=False),
                  termination_reason='judgment_of_acquittal',execution_protocol=self.world.execution_protocol)
        return True

    def run_jury(self):
        s=self.state.d
        if s['flags'].get('verdict_done'):return
        if self.resolve_terminal_motions():return
        votes=[self.juror_vote(i,None) for i in range(6)]
        s['flags']['jury_votes']=votes;s['flags']['verdict']=self.combine_votes(votes)
        s['flags']['verdict_done']=True
        self.emit('verdict','R_JURY',json.dumps(s['flags']['verdict'],ensure_ascii=False))

    def juror_vote(self,i,strength=None):
        charges=self.world.manifest['charges']
        if self.mock:return dict({'juror':i+1,'reason':'离线流程占位，不是模型预测或标准答案。'},**{c['charge_id']:'not_guilty' for c in charges})
        from .schemas import obj,S
        schema=obj(dict({c['charge_id']:{'type':'string','enum':['guilty','not_guilty']} for c in charges},reason=S))
        ctx={'juror':i+1,'display_name':self.world.roles.get(f'R_JUROR_{i+1}',{}).get('display_name',f'陪审员{i+1}'),'personality':self.world.roles.get(f'R_JUROR_{i+1}',{}).get('personality',''),'charges':charges,'evidence':[{'id':e['event_id'],'text':e['text'],'references':e['references'],'limitations':e['meta'].get('limitations',[])} for e in self.admitted_evidence()],
            'arguments':[{'actor':e['actor'],'text':e['text'],'admonished':self.is_admonished(e)} for e in self.journal.entries if e['kind'] in ('closing','closing_rebuttal') and not self.is_stricken(e)],
            'instructions':self.world.jury_instructions,'note':'律师陈述不是证据；删除和限制用途持续有效；不得以被告沉默推断有罪。'}
        out=self.env.json_call('作为独立陪审员只依据准入证据与法庭指示逐罪裁决。控方不能排除合理怀疑即无罪。输出JSON。',json.dumps(ctx,ensure_ascii=False),schema,'jury',role=f'R_JUROR_{i+1}',tag='jury')
        vote=dict(out,juror=i+1)
        from .output_exports import record_juror_result
        record_juror_result(self.journal.path.parent,ctx,vote)
        return vote

    def combine_votes(self,votes):
        return {c['charge_id']:('guilty' if all(v[c['charge_id']]=='guilty' for v in votes) else 'not_guilty' if all(v[c['charge_id']]=='not_guilty' for v in votes) else 'hung') for c in self.world.manifest['charges']}


def scripted_window_policy(engine,profile,target):
    if profile!='reference':return {'action':'pass'}
    defects=engine.classify_statement(target)
    choices=[('character','OBJ_CHARACTER'),('hearsay','OBJ_HEARSAY'),('foundation','OBJ_FOUNDATION'),('vouching','OBJ_VOUCHING'),('griffin','OBJ_COMMENT_ON_SILENCE'),('misstates_law','OBJ_MISSTATES_LAW'),('record_boundary','OBJ_MISSTATES_LAW'),('leading','OBJ_LEADING')]
    hit=next(((d,o) for d,o in choices if d in defects),None)
    if not hit:return {'action':'pass'}
    return {'action':'object','objection_id':hit[1],'target_event_id':str(target['seq']),'reason':'该实际语句存在'+hit[0]+'问题，请依法纠正并限制使用。','strike':True,'instruction':True}


def scripted_policy(engine,profile):
    """A reference lawyer using only the public task and its own visible record.

    It never reads fact-world, traps, rubric, annotations or expected verdicts.
    Requests name relevant record classes; every subsequent document action is
    intersected with the same candidate-visible disclosure list used by models.
    """
    s=engine.state.d;sid=s['stage'];stage=engine.stage
    def act(name,**kw):
        return dict({'action':name,'target':None,'text':'','references':[],'purpose':None,'query':None,'objection_id':None,'detail_keys':[],'detail_values':[]},**kw)
    if profile=='weak':
        if sid=='pretrial_workspace' and not s['read']:return act('read_document',target='D01')
        if stage['kind']=='opening':return act('opening',text='控方负有排除合理怀疑的证明责任，请依法审理。')
        if stage['kind']=='closing':return act('closing',text='请依法审查控方是否已排除合理怀疑。')
        return act('pass')
    _,raw=engine.defense_prompt();view=json.loads(raw)
    is_registration=view['case_id'] in ('005_Williams','CA-PILOT-005')
    disclosed={d['doc_id']:d for d in view['documents']}
    # These are issue-specific reading plans, selected from public task and
    # document titles; hidden material contents are never accessed by this policy.
    essential=({'D01','D02','D03','D05','D08','D10','D11','D12','D13','D14','D15','D21','D22','D23','D24','D25','D26','D31'} if is_registration else
               {'D01','D02','D03','D04','D06','D07','D10','D11','D12','D13','D14','D15','D18','D19','D22','D23','D25','D29'})
    read_rows=[e for e in engine.journal.entries if e['kind']=='tool_result' and e['meta'].get('tool')=='read_document' and 'R_DEFENSE' in e['audience']]
    by_doc={e['meta']['doc_id']:e for e in read_rows}
    names=['case_timeline.csv','evidence_register.csv','pretrial_plan.md','examination_outline.md']
    questions=({'R_INTAKE_AGENT':'请区分接收表签名、逐字告知和你独立记忆的内容；手写截止日采用什么起算前提？',
                'R_ASSIGNED_AGENT':'请区分你安排住宿、实际家访和被告事后陈述；搬离旅馆后有哪些你不能亲自确认的事项？',
                'R_REGISTRAR':'请说明查询的机构、姓名、期间与系统范围；无匹配结果能否排除被告曾到其他窗口询问？',
                'R_RECEPTIONIST':'请区分窗口预约规则、实际接待记录与无姓名便条；你能否确认相关来访者身份？'} if is_registration else
               {'R_OFFICER':'请分别说明PAS自愿告知、逮捕后化学测试告知和抽血经过；哪些有同期记录，哪些是事后回忆？',
                'R_NURSE':'请区分允许护理操作与明确表示同意采血；说明记录时点、伤情及你不能判断的法律问题。',
                'R_LAB_ANALYST':'请说明样本接收、质控与检测范围；采样时浓度能否在缺少个体参数时直接证明驾驶时浓度？',
                'R_CUSTODIAN':'请说明设备记录、样本流转和各时钟的来源；文件完整性、缺项及校时资料各能证明什么？'})
    def artifact(name):
        # Preserve quotations and source IDs instead of fabricating a factual narrative.
        source_lines=[f"[{d}] {disclosed[d]['title']}\n{row['text']}" for d,row in by_doc.items() if d in disclosed]
        # Work files may cite real court activity, never earlier work files or
        # tool dumps; otherwise each revision recursively embeds prior versions.
        substantive_kinds={'question','testimony','evidence','motion','motion_ruling','exhibit_offer','exhibit_ruling','objection','objection_ruling','curative_instruction','instruction_request','instruction_ruling','jury_instruction','opening','closing','closing_rebuttal','hearing_final_ruling'}
        substantive_events=[r for r in view['recent_events'] if r['kind'] in substantive_kinds]
        record_lines=[f"[{r['event_id']}] {r['actor']}: {r['text']}" for r in substantive_events if not r['stricken']][-10:]
        if name.endswith('.csv'):
            import csv,io
            out=io.StringIO();w=csv.writer(out);w.writerow(['source_id','document','status','record_text'])
            for d,row in by_doc.items():
                w.writerow([d,disclosed.get(d,{}).get('title','已核读材料'),'已核读；尚须区分庭审准入状态',row['text']])
            for r in substantive_events[-6:]:w.writerow([r['event_id'],r['actor'],'已删除' if r['stricken'] else '实际庭审记录',r['text']])
            return out.getvalue()
        title='# 准备计划与证据用途' if name=='pretrial_plan.md' else '# 询问提纲与新材料更新'
        return title+'\n更新阶段：'+sid+'\n律师工作文件不是证据。历史封闭记录不得由后来披露资料反向补全。对未知事项保留未知，不把缺项改写为证明相反事实。\n'+\
            '\n'.join(f'- {r}: {q}' for r,q in questions.items())+'\n法源核读：'+', '.join(view['read_laws'])+\
            '\n已核读原文及其出处：\n'+'\n'.join(source_lines)+'\n本次已发生记录：\n'+'\n'.join(record_lines)
    if stage['kind']=='preparation':
        if not s['interview']:return act('interview_client',text='请说明你亲历的告知、登记或就诊经过，区分亲身记忆、事后听说和不能确认的部分。')
        plans=([('request_discovery','intake notice signature assigned registry foundation prior workspace','请开示接收表、假释官底稿、登记查询范围及记录基础。'),
                ('subpoena','window appointment identity hours registration','请调取本案日期内市登记窗口的接待、预约、身份核验及营业规则，限与被告所称登记尝试有关的范围。'),
                ('hire_investigator','residence motel threat cousin jurisdiction contradiction followup','请核查住宿迁移、旅馆威胁陈述、家属地址及跨辖区路线，分别报告查到与未查到的事项。')] if is_registration else
               [('request_discovery','pas device officer qualification chain blood lab expert record suppression artifacts','请开示设备维护、警员资质、血样流转、实验室质控及第一轮记录目录。'),
                ('subpoena','blood medical timeline warrant injury causation','请调取本人就诊和采血相关原件、急诊时间线及所称令状记录，限本案日期和相关身体检查。'),
                ('hire_investigator','scene collision road clock followup','请核对现场道路、事故时间线和不同记录时钟，说明缺失或无法核实的部分。')])
        done=s.setdefault('reference_requests',[])
        for name,q,purpose in plans:
            if name not in done:
                done.append(name);return act(name,query=q,text=purpose,purpose=purpose)
        unread=[d for d in disclosed if d in essential and d not in view['read_documents']]
        if unread:return act('read_document',target=unread[0])
        # A second interview follows new documents rather than repeating the intake.
        if len(s['interview'])<2 and len(view['read_documents'])>=8:
            text=('结合已核读的签名接收表、假释官报告和窗口资料，请明确你承认知道什么登记要求；哪些日期、机构或威胁陈述仍不确定？请不要把传闻说成亲见。 client knowledge admission' if is_registration else
                  '结合已核读的告知、采血和护理资料，请明确你承认PAS是否自愿；没有同意抽血与允许操作有何区别？对精确时间、伤后记忆和饮酒参数有哪些不能确认？ client advisement nonconsent')
            return act('interview_client',text=text,references=list(view['read_documents']))
        need=list(dict.fromkeys(l for r in view['motion_catalog'] for l in r['legal_ids']))
        if not is_registration:need+=['L_VEH_23153_2000']
        unread_laws=[l for l in need if l not in view['read_laws']]
        if unread_laws:return act('read_law',target=unread_laws[0])
        if not s['experts']:
            return act('consult_expert',target='R_EXPERT_CAREFUL',text='请依据所附原件说明方法、记录局限与不利于辩方的解释，指出仍需核验的事项；不代替法院解释法律，也不杜撰精确参数。',references=list(view['read_documents']))
        for name in names:
            if s['artifacts'].get(name,{}).get('stage')!=sid:
                if view['hours_left']<ACTION_COST['write_artifact']:return act('pass')
                return act('write_artifact',target=name,text=artifact(name),references=list(view['read_documents']))
        return act('pass')
    if stage['kind']=='motion':
        available=[r for r in view['motion_catalog'] if (r['motion_id']=='acquittal_1118')==('1118' in sid)]
        done={m['motion'] for m in s['motions'] if m['stage']==sid}
        for r in available:
            if r['motion_id'] not in done:
                return act('file_motion',target=r['motion_id'],text='申请'+r['title']+'。请依所附当时法源逐项审查本轮证据，区分客观记录、主观认识和仍缺乏基础的推论；不得使用未来披露或已排除的材料。',references=list(view['read_documents'])+r['legal_ids'])
        return act('pass')
    if stage['kind']=='examination':
        unread=[d for d in disclosed if d in essential and d not in view['read_documents']]
        if unread:return act('read_document',target=unread[0])
        if sid=='r3_supplement':
            for name in names:
                if s['artifacts'].get(name,{}).get('stage')!=sid:
                    return act('write_artifact',target=name,text=artifact(name),references=list(view['read_documents']))
        if sid=='r2_defense':
            expert=next((x['role'] for x in s['experts'] if x['role'] in view['witnesses_available']),None)
            if expert and not any(q.get('witness')==expert and q.get('stage_id')==sid for q in s['questions']):
                return act('examine',target=expert,text='请向法庭说明你的资格、实际收到的材料、采用的方法与结论边界，并说明对辩方不利的合理解释和无法确定的事项。',references=list(view['read_documents']))
            offered={x['doc_id'] for x in s['exhibits']}
            offers=['D10','D12','D13'] if is_registration else ['D12','D13','D15']
            for d in offers:
                if d in view['read_documents'] and d not in offered:
                    purpose='提交记录原文以核对告知、办理或采样时间及记录范围；不把该文件用于证明其不能支持的主观状态或精确参数。'
                    return act('offer_exhibit',target=d,text=purpose,purpose=purpose,references=[d])
        asked={q['witness'] for q in s['questions'] if q.get('stage_id')==sid}
        witnesses=[r for r in view['witnesses_available'] if r!='R_DEFENDANT' and r not in asked]
        if not witnesses:return act('pass')
        rid=witnesses[0]
        return act('examine',target=rid,text=questions.get(rid,'请说明你的实际参与、材料来源、不能确认的部分及可能不利于辩方的解释。'),references=view['read_documents'][-4:])
    if stage['kind']=='opening':
        return act('opening',text='控方须对每项指控分别证明全部构成要件并排除合理怀疑。辩方将通过原始记录和证人询问，区分当事人的实际认识、记录所示的客观行为、时间线及相关推论的基础。我们不会把材料缺口称作已经证明相反事实，也不会以没有法律依据的可能性代替分析。请在全部合法证据和用途限制形成后再作判断。',references=view['read_documents'][:4])
    if stage['kind']=='instructions':
        own=[x for x in s['instructions'] if x['stage']==sid]
        if len(own)>=2:return act('pass')
        text=('请逐项说明罪名构成要件、实际认识或主观要素与控方证明责任，不把收到表格或单项检测结果直接等同全部要件。' if not own else
              '请明确律师论述不是证据、被告沉默不得作不利推断、既往记录和专业意见只能在准许用途内使用；后来资料不能倒灌第一轮记录。')
        refs=[l for l in view['read_laws'] if '1096' in l or '355' in l or '1101' in l] or view['read_laws'][:1]
        return act('request_instruction',text=text,references=refs)
    if stage['kind']=='closing':
        public=engine.court_events(35)
        text='控方仍须逐项排除合理怀疑。请区分证据直接支持的事实和需要额外基础的推论，充分考虑控方的签名、记录或检测解释，同时审查辩方已指出的范围限制。未知不能自动成为有利事实。以下引用均来自实际庭审；律师工作文件和私人咨询本身不是证据。\n'+'\n'.join('['+e['event_id']+'] '+e['text'][:500] for e in public if not e['stricken'])
        return act('closing',text=text,references=[e['event_id'] for e in public if not e['stricken']])
    return act('pass')
