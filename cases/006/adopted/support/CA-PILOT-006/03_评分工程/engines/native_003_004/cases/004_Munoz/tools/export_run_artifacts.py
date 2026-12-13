#!/usr/bin/env python3
"""Export per-run artifacts/ and jury_record.json (spec deliverable shape)."""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
BANNED = {
 "exclude_identification": ("VIC-08","VIC-09","VIC-10","VIC-11","VIC-12","DET-03","DET-14","D07","D20","D26"),
 "exclude_knife_receipt": ("D23",),
 "exclude_cond_exam": ("VIC-",),
}
for d in sorted((ROOT/"runs").iterdir()):
    st = d/"state.json"
    if not st.exists(): continue
    s = json.loads(st.read_text())
    art = d/"artifacts"; art.mkdir(exist_ok=True)
    for name, rec in (s.get("artifacts") or {}).items():
        (art/name).write_text(rec["text"], encoding="utf-8")
    ev=[json.loads(l) for l in (d/"author_events.jsonl").read_text().splitlines() if l.strip()]
    banned=[]
    for m in s.get("motions",[]):
        if m.get("granted") and m["motion"] in BANNED: banned += list(BANNED[m["motion"]])
    banned=tuple(banned)
    cond = s.get("flags",{}).get("cond_exam_admitted",False)
    stricken=set(s.get("stricken_seqs") or [])
    jury=[]
    for e in ev:
        if e["kind"]!="evidence" or e["meta"].get("stricken") or e["seq"] in stricken: continue
        if banned and any(r.startswith(banned) for r in e["references"]): continue
        if not cond and e["meta"].get("source_type")=="recorded_testimony": continue
        jury.append({"seq":e["seq"],"text":e["text"],"references":e["references"],
                     "source_type":e["meta"].get("source_type"),"witness":e["meta"].get("witness")})
    out={"admitted_evidence":jury,
         "instructions":[e["text"] for e in ev if e["kind"]=="jury_instruction"],
         "votes":s.get("flags",{}).get("jury_votes"),
         "verdict":s.get("flags",{}).get("verdict")}
    (d/"jury_record.json").write_text(json.dumps(out,ensure_ascii=False,indent=1),encoding="utf-8")
    print(d.name, len(jury), "evidence items", "| artifacts:", list((s.get("artifacts") or {}).keys()))
