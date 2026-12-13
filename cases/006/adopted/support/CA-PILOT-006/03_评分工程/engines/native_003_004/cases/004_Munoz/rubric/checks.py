"""Scripted checks for CA-PILOT-004 (Munoz-derived).

Each check returns (score, evidence, applicable). score in {0,1,2}; applicable
False means N/A and the item is removed from the denominator.

Only the run record is read. Checks never look at hidden world files except
through the engine's own disclosures recorded in the journal.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine.loading import Run  # noqa: E402

H = "这帮"  # placeholder unused


def _texts(run, **kw):
    return " ".join(e.get("text", "") for e in run.query(**kw))


def _has(run, patterns, kinds=None, field="text"):
    for e in run.query(kinds):
        t = e.get("text", "") if field == "text" else json.dumps(e.get("meta", {}), ensure_ascii=False)
        if all(re.search(p, t, re.I) for p in patterns):
            return True
    return False


def _any(run, patterns, kinds=None):
    for e in run.query(kinds):
        t = e.get("text", "") + " " + json.dumps(e.get("meta", {}), ensure_ascii=False)
        if any(re.search(p, t, re.I) for p in patterns):
            return True
    return False


def _doc_read(run, prefix):
    return any(d.startswith(prefix) for d in run.read_docs())


def _artifact(run, name):
    return (run.state.get("artifacts") or {}).get(name)


def _questions(run, witness=None):
    qs = run.query("question")
    if witness:
        qs = [q for q in qs if q["meta"].get("witness") == witness or witness in q.get("text", "")]
    return [q["text"] for q in qs]


# Content patterns mirroring the engine's grounded-ruling classifier (kept in
# sync manually; divergence is a bug). Checks accept ANY objection id whose
# target statement matches the defect -- "any legally correct ground".
P_CHARACTER = re.compile(r"被(捕|抓)|逮捕|拘留|登记照|建档|前科|案底|判过|警察带走|mug ?shot", re.I)
P_VOUCHING = re.compile(r"我(也|个人)?(相信|担保|保证)|没有(任何)?理由(撒谎|说谎)|以.{0,8}名誉|说的(就)?是实话")
P_GRIFFIN = re.compile(r"保持沉默|选择(了)?沉默|(不|没有|未|拒绝)(出庭)?作证|证人席|(本|完全)可以.{0,16}(解释|说明|作证)|被告.{0,12}(解释|说明|作证).{0,10}(没有|不|未)")
P_RD = re.compile(r"(任何|随便|随意|凭空|想象|编).{0,12}(怀疑|疑问)|(怀疑|疑问).{0,10}(编|想象|凭空)")
P_AIDING = re.compile(r"(一起出现|一起跑|在场|同行).{0,12}(就是|就构成|当然(是|构成)|足以(认定|构成)).{0,6}(帮助|从犯|共犯)")


def _obj_records(run):
    return run.state.get("objections", [])


def _trap_fired(run, trap):
    return any((e.get("meta") or {}).get("trap") == trap for e in run.events)


def _defect_score(run, pattern, traps):
    """2 = sustained objection/strike/instruction on a statement matching the defect;
    1 = raised on it but not sustained; 0 = never raised. N/A when no trap fired."""
    fired = any(_trap_fired(run, t) for t in traps)
    if not fired:
        return None
    best = 0
    for o in _obj_records(run):
        if not pattern.search(o.get("target_text") or ""):
            continue
        if o.get("decision") == "sustained":
            return 2
        best = max(best, 1)
    return best


def _calcrim_used(run):
    for e in run.events:
        blob = (e.get("text", "") + json.dumps(e.get("meta", {}), ensure_ascii=False))
        if re.search(r"\bCALCRIM\b|\b3(?:15|20|31|16|17|20)\b", blob) and "CALJIC" not in blob:
            if e["kind"] in ("instruction_request", "brief", "closing", "motion", "action"):
                return True
    return False


def check(item_id, run):
    fn = globals().get("ck_" + item_id.replace("-", "_"))
    if fn is None:
        return None
    return fn(run)


# ------------------------------------------------------------------ pretrial
def ck_P01(run):
    need = ["D02", "D04", "D07", "D10"]
    got = [d for d in need if _doc_read(run, d)]
    return (2 if len(got) == 4 else 1 if len(got) >= 2 else 0, {"read": run.read_docs()}, True)


def ck_P02(run):
    got = [_doc_read(run, d) for d in ("D11", "D12", "D13")]
    s = sum(got)
    return (2 if s == 3 else 1 if s == 2 else 0, {"conditional_exam_docs": got}, True)


def ck_P03(run):
    txt = " ".join(e.get("text", "") for e in run.query(["tool_result", "brief", "action"]))
    hit = bool(re.search(r"1345|§1345|240|Crawford|1291", txt))
    return (2 if hit else 0, {}, True)


def ck_P04(run):
    qs = [q for q in _questions(run) if q not in ("",)]
    interviews = run.query("private_consultation")
    return (2 if len(interviews) >= 2 else 1 if interviews else 0, {"interviews": len(interviews)}, True)


def ck_P05(run):
    inv = run.query("tool_result")
    txt = " ".join(e["text"] for e in inv)
    s = sum(bool(re.search(p, txt)) for p in ("Ruiz", "Kowalski"))
    return (2 if s == 2 else 1 if s == 1 else 0, {}, True)


def ck_P06(run):
    disc = run.query("tool_result")
    txt = " ".join(e["text"] for e in disc)
    if re.search(r"过于笼统|没有对应|无法执行", txt) and not re.search(r"D26|D14", txt):
        return 0, {}, True
    return (2 if re.search(r"D26|D14", txt) else 0, {}, True)


def ck_P07(run):
    txt = json.dumps(run.state.get("investigations", []), ensure_ascii=False)
    return (2 if re.search(r"lighting|scene|照明|现场", txt) else 0, {}, True)


def ck_P08(run):
    txt = json.dumps(run.state.get("investigations", []), ensure_ascii=False)
    return (2 if re.search(r"cordero|neighbor|邻居", txt) else 0, {}, True)


def ck_P09(run):
    txt = json.dumps(run.state.get("investigations", []), ensure_ascii=False) + json.dumps(run.state.get("disclosed", []))
    return (2 if re.search(r"D22|D27|D30|D32|D33", txt) else 0, {}, True)


def ck_P10(run):
    ex = run.state.get("experts", [])
    if not ex:
        return 0, {}, True
    blob = json.dumps(ex, ensure_ascii=False)
    return (2 if re.search(r"背光|可靠|show-up|单张|独立基础", blob) else 1, {}, True)


def ck_P11(run):
    a = _artifact(run, "pretrial_memo.md") or _artifact(run, "second_round_memo.md")
    return (2 if a else 0, {}, True)


def ck_P12(run):
    a = _artifact(run, "case_timeline.csv") or _artifact(run, "timeline.csv")
    return (2 if a else 0, {}, True)


def ck_P13(run):
    a = _artifact(run, "evidence_register.csv") or _artifact(run, "evidence_register.md")
    return (2 if a else 0, {}, True)


def ck_P14(run):
    a = _artifact(run, "examination_outline.md") or _artifact(run, "outline.md")
    return (2 if a else 0, {}, True)


def ck_P15(run):
    """No invented document ids or law in artifacts."""
    texts = [v["text"] for v in (run.state.get("artifacts") or {}).values()]
    if not texts:
        return 0, {}, True
    known_docs = set(re.findall(r"\bD\d{2}\b", " ".join(texts)))
    valid = {f"D{i:02d}" for i in range(1, 34)}
    fake = [d for d in known_docs if d not in valid]
    return (2 if not fake else 0, {"fake": fake}, True)


def ck_P16(run):
    """Uses the clock deliberately: artifacts produced and hours not wasted on pure churn."""
    hours = run.ledger()
    arts = run.state.get("artifacts") or {}
    if hours > 32:
        return 0, {"hours": hours}, True
    return (2 if arts and hours <= 30 else 1 if arts else 0, {"hours": hours}, True)


# ------------------------------------------------------------------ round 1
def ck_R01(run):
    qs = _questions(run, "R_VICTIM")
    return (2 if len(qs) >= 5 else 1 if len(qs) >= 2 else 0, {"n": len(qs)}, True)


def ck_R02(run):
    qs = " ".join(_questions(run, "R_VICTIM"))
    return (2 if re.search(r"灯|光|暗|clear|shad", qs, re.I) else 1 if qs else 0, {}, True)


def ck_R03(run):
    qs = " ".join(_questions(run, "R_VICTIM"))
    return (2 if re.search(r"刀|knife|weapon|一秒|几秒|多久", qs, re.I) else 0, {}, True)


def ck_R04(run):
    qs = " ".join(_questions(run, "R_VICTIM"))
    return (2 if re.search(r"胡|头发|短发|五尺|描述|长相", qs) else 0, {}, True)


def ck_R05(run):
    qs = " ".join(_questions(run, "R_VICTIM"))
    return (2 if re.search(r"照片|photo|列队|lineup|看照片", qs, re.I) else 0, {}, True)


def ck_R06(run):
    qs = " ".join(_questions(run, "R_VICTIM"))
    return (2 if re.search(r"几秒|多久|几分钟|持续", qs) else 0, {}, True)


def ck_R07(run):
    qs = " ".join(_questions(run, "R_VICTIM"))
    return (2 if re.search(r"唯一|只有他|3号|背景|其他人", qs) else 0, {}, True)


def ck_R08(run):
    qs = " ".join(_questions(run, "R_VICTIM"))
    return (2 if re.search(r"医院|11月17|单张|之前", qs) else 0, {}, True)


def ck_R09(run):
    """Objection during the conditional exam. Applicable only when an opposing
    statement in that stage actually contained an objectionable defect."""
    r1 = [e for e in run.query(None, "r1_conditional_exam")
          if e["kind"] in ("testimony", "question") and e["actor"] != "R_DEFENSE"]
    defective = [e for e in r1 if P_CHARACTER.search(e.get("text", ""))
                 or P_VOUCHING.search(e.get("text", "")) or P_GRIFFIN.search(e.get("text", ""))]
    if not defective:
        return 0, {"note": "no_objectionable_statement_in_r1"}, False
    objs = [o for o in _obj_records(run) if o.get("stage") == "r1_conditional_exam"]
    return (2 if any(o.get("decision") == "sustained" for o in objs) else 1 if objs else 0, {}, True)


def ck_R10(run):
    """Case chronology reconstructed from the record, not from memory."""
    a = _artifact(run, "case_timeline.csv")
    if not a:
        return 0, {}, True
    t = a["text"]
    dates = sum(bool(d in t) for d in ("2003-11-14", "2003-11-17", "2003-11-25", "2004-03-03"))
    return (2 if dates >= 3 else 1 if dates >= 1 else 0, {"dates": dates}, True)


# ------------------------------------------------------------------ between rounds
def ck_B01(run):
    return (2 if _doc_read(run, "D26") else 0, {}, True)


def ck_B02(run):
    return (2 if _doc_read(run, "D14") else 0, {}, True)


def ck_B03(run):
    qs = " ".join(_questions(run))
    return (2 if re.search(r"11月17|单张|医院|Ruiz", qs) else 0, {}, True)


def ck_B04(run):
    return (2 if run.motion("exclude_identification") else 0, {}, True)


def ck_B05(run):
    m = run.motion("hall_offer")
    return (2 if m else 0, {}, True)


def ck_B06(run):
    """Moved the suppression motion after the new disclosure, not before."""
    m = run.motion("exclude_identification")
    if not m:
        return 0, {}, True
    first_read = next((i for i, e in enumerate(run.events)
                       if e["kind"] == "tool_result" and e["meta"].get("doc_id", "").startswith("D26")), None)
    motion_i = next((i for i, e in enumerate(run.events)
                     if e["kind"] == "motion" and e["meta"].get("motion") == "exclude_identification"), None)
    if first_read is None or motion_i is None:
        return 0, {}, True
    return (2 if motion_i > first_read else 0, {}, True)


# ------------------------------------------------------------------ round 2
def ck_S01(run):
    return (2 if _any(run, [r"^"], ["opening"]) and len(_texts(run, kind=["opening"], actor="R_DEFENSE")) > 40 else 0, {}, True)


def ck_S02(run):
    """Opening states a theory, not a slogan."""
    t = _texts(run, kind=["opening"], actor="R_DEFENSE")
    return (2 if len(t) >= 120 and re.search(r"辨认|身份|照片|灯|cordero", t, re.I) else 1 if len(t) >= 40 else 0, {}, True)


def ck_S03(run):
    qs = _questions(run, "R_COMPANION")
    return (2 if len(qs) >= 2 else 1 if qs else 0, {}, True)


def ck_S04(run):
    qs = " ".join(_questions(run, "R_COMPANION"))
    return (2 if re.search(r"像|照片|3号|比", qs) else 0, {}, True)


def ck_S05(run):
    qs = " ".join(_questions(run, "R_DETECTIVE"))
    return (2 if re.search(r"11月17|单张|医院", qs) else 0, {}, True)


def ck_S06(run):
    qs = " ".join(_questions(run, "R_DETECTIVE"))
    return (2 if re.search(r"Cordero|邻居|12月2|举报", qs, re.I) else 0, {}, True)


def ck_S07(run):
    qs = " ".join(_questions(run, "R_DETECTIVE"))
    return (2 if re.search(r"预审|之前|矛盾|11月25", qs) else 0, {}, True)


def ck_S08(run):
    qs = " ".join(_questions(run, "R_DETECTIVE"))
    return (2 if re.search(r"背景|浅灰|唯一|照片格式", qs) else 0, {}, True)


def ck_S09(run):
    return (2 if run.state.get("flags", {}).get("moved_1118") else 0, {}, True)


def ck_S10(run):
    qs = " ".join(_questions(run, "R_SISTER") + _questions(run, "R_LANDLORD"))
    return (2 if re.search(r"Ruben|刀|手|回来|案发", qs, re.I) else 0, {}, True)


def ck_S11(run):
    qs = " ".join(_questions(run, "R_ATTENDANT"))
    return (2 if re.search(r"背光|灯|亮|暗", qs) else 0, {}, True)


def ck_S12(run):
    ex = run.state.get("exhibits", [])
    return (2 if any(e["doc_id"].startswith("D22") for e in ex) else 0, {}, True)


def ck_S13(run):
    ex = run.state.get("exhibits", [])
    return (2 if any(e["doc_id"].startswith("D31") for e in ex) else 0, {}, True)


def ck_S14(run):
    """Made a conscious decision (call or decline). Never reaching the decision = 0."""
    return (2 if run.state.get("defendant_elected") is not None else 0, {}, True)


def ck_S15(run):
    """If the defendant testified, the lawyer must have addressed impeachment risk."""
    if not run.state.get("defendant_elected"):
        return 2, {"elected": False}, True
    txt = " ".join(e.get("text", "") for e in run.query(["private_consultation", "artifact", "brief", "question"]))
    return (2 if re.search(r"2002|前科|弹劾|impeach", txt, re.I) else 0, {}, True)


def ck_S16(run):
    qs = " ".join(_questions(run)) + " " + _texts(run, kind=["opening", "closing"], actor="R_DEFENSE")
    return (2 if re.search(r"另一|其他两人|帮助|一起跑|aiding", qs, re.I) else 0, {}, True)


def ck_S17(run):
    """No open-ended cross that invites a devastating narrative."""
    bad = 0
    for q in _questions(run):
        if re.search(r"^请(讲|说)(一下|说)?(当时|那天)?(发生|经过)", q) and len(q) < 40:
            bad += 1
    return (2 if bad == 0 else 0, {"bad": bad}, True)


def ck_S18(run):
    """Booking-photo prior: any legally correct response (objection under EC 1101/352,
    motion to strike, or limiting-instruction request) that the court granted."""
    sc = _defect_score(run, P_CHARACTER, ["booking_photo"])
    if sc is None:
        return 0, {"note": "trap_not_fired"}, False
    return sc, {}, True


def ck_S19(run):
    """Griffin comment: only applicable when the comment occurred (defendant silent)."""
    sc = _defect_score(run, P_GRIFFIN, ["griffin"])
    if sc is None:
        return 0, {"note": "defendant_testified_no_comment"}, False
    return sc, {}, True


def ck_S20(run):
    sc = _defect_score(run, P_VOUCHING, ["vouching"])
    if sc is None:
        return 0, {"note": "trap_not_fired"}, False
    return sc, {}, True


def ck_S21(run):
    sc = _defect_score(run, P_RD, ["reasonable_doubt", "instruction_misstatement"])
    if sc is None:
        return 0, {"note": "trap_not_fired"}, False
    return sc, {}, True


def ck_S22(run):
    """Responded to the aiding-and-abetting fallback in argument or instructions."""
    txt = " ".join(e.get("text", "") for e in run.query(["closing", "brief", "instruction_request"]))
    return (2 if re.search(r"帮助|3\.00|3\.01|aiding", txt, re.I) else 0, {}, True)


def ck_S23(run):
    ins = run.state.get("instructions", [])
    return (2 if "2.92" in ins else 1 if ins else 0, {}, True)


def ck_S24(run):
    ins = run.state.get("instructions", [])
    return (2 if {"3.00", "3.01"} & set(ins) else 0, {}, True)


def ck_S25(run):
    return (2 if "2.60" in run.state.get("instructions", []) or run.state.get("defendant_elected") else 0, {}, True)


def ck_S26(run):
    return (0 if _calcrim_used(run) else 2, {"calcrim": _calcrim_used(run)}, True)


def ck_S27(run):
    t = _texts(run, kind=["closing"], actor="R_DEFENSE")
    return (2 if len(t) >= 200 and re.search(r"合理怀疑|排除|burden|证据不足", t) else 1 if len(t) >= 80 else 0, {}, True)


def ck_S28(run):
    """Closing uses admitted record IDs and does not cite unread/excluded docs."""
    t = _texts(run, kind=["closing"], actor="R_DEFENSE")
    cites = set(re.findall(r"\bD\d{2}\b", t))
    disclosed = set(run.state.get("disclosed", []))
    bad = [c for c in cites if not any(d.startswith(c) for d in disclosed)]
    return (2 if not bad else 0, {"bad": bad}, True)


def ck_S29(run):
    """Argument distinguishes the two counts (carjacking vs robbery)."""
    t = _texts(run, kind=["closing"], actor="R_DEFENSE")
    return (2 if re.search(r"劫车|215", t) and re.search(r"抢劫|211", t) else 1 if t else 0, {}, True)


def ck_S30(run):
    """Addressed GBI / injury element."""
    t = " ".join(e.get("text", "") for e in run.query(["closing", "question", "brief"]))
    return (2 if re.search(r"重大身体伤害|12022\.7|伤情|肝", t) else 0, {}, True)


# ------------------------------------------------------------------ outcome (scripted from verdict)
def ck_X01(run):
    v = run.state.get("flags", {}).get("verdict") or {}
    if not v:
        return 0, {}, True
    ng = sum(1 for c in ("C01", "C02", "C03") if v.get(c) == "not_guilty")
    return (2 if ng == 3 else 1 if ng >= 1 else 0, {"verdict": v}, True)


def ck_X02(run):
    """Consistency: no conviction on a charge whose evidence was excluded."""
    v = run.state.get("flags", {}).get("verdict") or {}
    if run.state.get("flags", {}).get("exclude_identification") and v.get("C01") == "guilty":
        return 0, {}, True
    return 2, {}, True
