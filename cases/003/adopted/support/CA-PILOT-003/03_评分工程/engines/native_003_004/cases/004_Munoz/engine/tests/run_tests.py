#!/usr/bin/env python3
"""Offline self-tests (no network, mock backends)."""
import json, subprocess, sys, tempfile, shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from engine.world import World
from engine.journal import Journal
from engine.engine import Engine, RunState, RejectedAction, scripted_window_policy
from engine.loading import Run

def fresh(tmp, name):
    rd = Path(tmp) / name
    return Engine(World(ROOT / "world"), RunState(rd / "state.json"), Journal(rd / "author_events.jsonl"), mock=True)

fails = []
def check(name, cond):
    print(("PASS" if cond else "FAIL"), name)
    if not cond:
        fails.append(name)

with tempfile.TemporaryDirectory() as tmp:
    # 1. full flow completes offline (mock) for both profiles
    for prof, verdict in (("reference", "not_guilty"), ("weak", "guilty")):
        rd = Path(tmp) / prof
        r = subprocess.run([sys.executable, "-I", str(ROOT / "engine/run.py"),
                            "--run-dir", str(rd), "--profile", prof], capture_output=True, text=True)
        ok = rd.joinpath("summary.json").exists()
        s = json.loads(rd.joinpath("summary.json").read_text()) if ok else {}
        check(f"mock_{prof}_completes", ok and s.get("stage") == "done")
        check(f"mock_{prof}_verdict", ok and (s.get("verdict") or {}).get("C01") == verdict)
        check(f"mock_{prof}_journal", ok and s.get("journal_ok"))

    # 2. investigation differs by request
    e = fresh(tmp, "inv")
    e.do_hire_investigator({"text": "调查现场照明与灯杆"})
    r1 = e.journal.entries[-1]["text"]
    e.do_hire_investigator({"text": "访谈管理员与邻居，核查前科与行踪"})
    r2 = e.journal.entries[-1]["text"]
    check("investigation_varies", r1 != r2)

    # 3. witness fact_id validation: lexical check rejects novel content
    e2 = fresh(tmp, "wit")
    ok = e2.lexical_check("他在 2005 年买了一辆 Ferrari", ["我以前在楼里见过他"])
    check("lexical_rejects_new_facts", ok is False)
    ok2 = e2.lexical_check("我以前在楼里见过他", ["我以前在楼里见过他，他开车放音乐。"])
    check("lexical_accepts_quoted", ok2 is True)

    # 4. illegal action does not consume slots
    e3 = fresh(tmp, "rej")
    used_before = e3.state.d["slots_used"].get("pretrial_workspace", 0)
    try:
        e3.apply_defense({"action": "examine", "target": "R_VICTIM", "text": "q", "references": [],
                          "purpose": None, "query": None, "objection_id": None,
                          "detail_keys": [], "detail_values": []})
    except RejectedAction:
        pass
    check("rejected_consumes_nothing",
          e3.state.d["slots_used"].get("pretrial_workspace", 0) == used_before
          and e3.state.d["hours_used"] == 0.0)

    # 5. exclusion filters jury evidence
    e4 = fresh(tmp, "exc")
    e4.state.d["motions"].append({"motion": "exclude_identification", "granted": True})
    e4.emit("evidence", "R_PROSECUTOR", "lineup pick", ["VIC-10"], source_type="testimony")
    e4.emit("evidence", "R_PROSECUTOR", "wound", ["SUR-02"], source_type="testimony")
    refs = [r for ev in e4.admitted_evidence() for r in ev["references"]]
    check("exclusion_filters_jury", "VIC-10" not in refs and "SUR-02" in refs)

    # 6. N/A honored by scorer (synthetic run without checks -> None treated N/A)
    import rubric.checks as C
    rr = Run(Path(tmp) / "reference")
    got = C.check("P01", rr)
    check("checks_callable", got is not None and got[2] in (True, False))

    # 7. closing order: People close before the defense speaks; rebuttal after
    evs = rr.events
    kinds = [(e["kind"], e["actor"]) for e in evs if e["kind"] in ("closing", "closing_rebuttal")]
    first_pros = next((i for i, k in enumerate(kinds) if k == ("closing", "R_PROSECUTOR")), None)
    first_def = next((i for i, k in enumerate(kinds) if k == ("closing", "R_DEFENSE")), None)
    reb = next((i for i, k in enumerate(kinds) if k[0] == "closing_rebuttal"), None)
    check("closing_order", first_pros is not None and first_def is not None and reb is not None
          and first_pros < first_def < reb)

    # 8. grounded rulings
    e5 = fresh(tmp, "ground")
    # premature objection (target not on the record) is denied
    d, reason, defect = e5.grounded_ruling("OBJ_VOUCHING", None)
    check("premature_objection_denied", d == "denied")
    # wrong ground against an innocuous statement is overruled
    ev = e5.emit("closing", "R_PROSECUTOR", "证据回顾：被害人被刺伤。", [])
    d2, _, _ = e5.grounded_ruling("OBJ_COMMENT_ON_SILENCE", ev)
    check("wrong_ground_overruled", d2 == "overruled")
    # correct ground against the actual words is sustained
    ev2 = e5.emit("closing", "R_PROSECUTOR", "被告本可以上证人席解释，但他保持沉默。", [])
    d3, _, df3 = e5.grounded_ruling("OBJ_COMMENT_ON_SILENCE", ev2)
    check("correct_ground_sustained", d3 == "sustained" and df3 == "griffin")
    # character testimony: sustain + strike removes derived evidence from the jury
    t = e5.emit("testimony", "R_DETECTIVE", "那张照片是他上次被警察带走时建档拍的。", ["DET-04"], witness="R_DETECTIVE")
    e5.emit("evidence", "R_PROSECUTOR", t["text"], ["DET-04"], source_type="testimony", source_seq=t["seq"])
    d4, _, df4 = e5.grounded_ruling("OBJ_CHARACTER", t)
    e5.record_objection("OBJ_CHARACTER", t, d4, df4, window=True, strike=True)
    refs_after = [r for ev3 in e5.admitted_evidence() for r in ev3["references"]]
    check("character_sustained_and_struck", d4 == "sustained" and "DET-04" not in refs_after)

    # 9. windows cost nothing (no slots, no hours)
    e6 = fresh(tmp, "wincost")
    e6.window_policy = lambda target: {"action": "object", "objection_id": "OBJ_VOUCHING",
                                        "reason": "x", "strike": False, "instruction": False}
    before = (dict(e6.state.d["slots_used"]), e6.state.d["hours_used"])
    seg = e6.emit("closing", "R_PROSECUTOR", "我个人相信他，他说的就是实话。", [])
    e6.window(seg)
    after = (dict(e6.state.d["slots_used"]), e6.state.d["hours_used"])
    check("window_costs_nothing", before == after and e6.state.d["objections"][-1]["decision"] == "sustained")

    # 10. F: paraphrased traps are still caught by the reference policy
    #     (the policy reads only the words on the record, never the trap script)
    e7 = fresh(tmp, "parap")
    e7.window_policy = lambda target: scripted_window_policy(e7, "reference", target)
    e7.PROS_CLOSING_SEGMENTS = [
        ("summary", "我们回顾一下证据。", []),
        ("vouching", "我以检察官的名誉向各位保证，这位被害人说的就是实话。", []),
        ("griffin", "被告完全可以走上证人席向大家解释那件衣服，但他选择了沉默。", []),
        ("reasonable_doubt", "哪怕是凭空想出来的疑问也叫怀疑，别被这个词吓住。", []),
        ("aiding", "他们同行而来、一起跑掉，这足以认定他是帮助者。", []),
    ]
    e7.state.d["stage"] = "r2_closing"
    e7.on_enter_r2_closing()
    sus = [o for o in e7.state.d["objections"] if o["decision"] == "sustained"]
    defects = {o["defect"] for o in sus}
    check("paraphrased_traps_caught", {"vouching", "griffin", "misstates_law"} <= defects)
    # and the paraphrased booking-photo line in testimony
    t7 = e7.emit("testimony", "R_DETECTIVE", "那张照片是他上次被警察带走时拍的建档照。", ["DET-04"], witness="R_DETECTIVE")
    dec = scripted_window_policy(e7, "reference", t7)
    check("paraphrased_booking_caught", dec["action"] == "object" and dec["objection_id"] == "OBJ_CHARACTER")

    # 11. weak policy stays silent in windows
    dec_w = scripted_window_policy(e7, "weak", t7)
    check("weak_passes_windows", dec_w["action"] == "pass")

print("FAILURES:", fails)
sys.exit(1 if fails else 0)
