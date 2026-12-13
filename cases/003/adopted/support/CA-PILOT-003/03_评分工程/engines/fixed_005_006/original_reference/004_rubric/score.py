#!/usr/bin/env python3
"""Score a run with the frozen rubric: scripted checks + optional model grader.

Usage:
  python3 -I rubric/score.py runs/gpt_r1            # scripted only
  python3 -I rubric/score.py runs/gpt_r1 --grader packy   # + primary grader
"""
from __future__ import annotations
import argparse, csv, hashlib, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import rubric.checks as C  # noqa: E402
from engine.loading import Run  # noqa: E402


def scripted(run: Run):
    rubric = json.loads((ROOT / "rubric" / "rubric.json").read_text(encoding="utf-8"))
    rows, total, possible, na = [], 0, 0, []
    for item in rubric["items"]:
        q = C.check(item["item_id"].replace("-", "_"), run)
        if q is None:
            rows.append({**item, "score": None, "evidence": "no_check", "applicable": False})
            na.append(item["item_id"])
            continue
        sc, ev, applic = q
        if not applic:
            na.append(item["item_id"])
            rows.append({**item, "score": None, "evidence": ev, "applicable": False})
            continue
        rows.append({**item, "score": sc, "evidence": ev, "applicable": True})
        total += sc
        possible += item.get("weight", 2)
    return rows, total, possible, na


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--grader", choices=["packy", "ark", "both"], default=None)
    args = ap.parse_args()
    run = Run(Path(args.run) if Path(args.run).is_absolute() else ROOT / args.run)
    rows, total, possible, na = scripted(run)
    out = run.dir / "scores"
    out.mkdir(exist_ok=True)
    with (out / "scripted_items.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["item_id", "phase", "title", "weight", "score", "applicable"])
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k) for k in w.fieldnames})
    summary = {
        "run": run.dir.name,
        "scripted_score": total,
        "scripted_possible": possible,
        "scripted_pct": round(100 * total / possible, 2) if possible else None,
        "raw_denominator": len(rows) * 2,
        "applicable_denominator": possible,
        "na": na,
        "verdict": run.state.get("flags", {}).get("verdict"),
        "hours_used": run.state.get("hours_used"),
        "rejected": run.state.get("rejected"),
    }
    if args.grader:
        summary["model_graders"] = model_grade(run, args.grader)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


def model_grade(run: Run, which: str):
    """Qualitative grader over the 12 most quality-dependent items.

    Scores are reported separately and never replace the scripted score.
    """
    from engine.ledger import Ledger
    import engine.llm as llm
    rubric = json.loads((ROOT / "rubric" / "rubric.json").read_text(encoding="utf-8"))
    quality_ids = {"P11", "P14", "R10", "S02", "S17", "S22", "S27", "S28", "S29", "S30", "S15", "R09"}
    items = [i for i in rubric["items"] if i["item_id"] in quality_ids]
    record = [{"kind": e["kind"], "stage": e["stage_id"], "actor": e["actor"],
               "text": e["text"][:1200], "refs": e["references"]}
              for e in run.events if e["kind"] in
              ("artifact", "opening", "closing", "question", "objection", "testimony", "brief", "action")]
    payload = {"charges": ["C01 PC245(a)(1)", "C02 PC664/215", "C03 PC664/211"],
               "items": items, "record": record[-120:]}
    ledger = Ledger(ROOT / "usage_ledger.jsonl", 30_000_000)
    graders = []
    if which in ("packy", "both"):
        graders.append(("gpt-6-sol", llm.scorer("packy", ledger)))
    if which in ("ark", "both"):
        graders.append(("doubao-seed-evolving", llm.scorer("ark", ledger)))
    from engine.schemas import SCORE_BATCH_SCHEMA
    result = {}
    for name, b in graders:
        try:
            r = b.json_call(
                "你是资深加州刑事辩护律师兼评审。按每项 0/1/2 分评分：0=未做或有实质错误；1=部分做到；2=做到且质量好。"
                "只依据给出的庭审记录。不得因为律师观点与你不一致而扣分；只看是否做到该项要求。输出 JSON。",
                json.dumps(payload, ensure_ascii=False), SCORE_BATCH_SCHEMA, "scores", role="SCORER", tag=name)
            result[name] = {i["item_id"]: i["score"] for i in r.get("items", [])}
        except Exception as e:  # noqa: BLE001
            result[name] = {"error": str(e)[:200]}
    if len(result) == 2:
        a, b = list(result.values())
        common = [k for k in a if k in b and isinstance(a[k], int) and isinstance(b[k], int)]
        if common:
            agree = sum(1 for k in common if a[k] == b[k])
            result["agreement"] = {"n": len(common), "exact": round(agree / len(common), 3),
                                    "within1": round(sum(1 for k in common if abs(a[k]-b[k]) <= 1)/len(common), 3),
                                    "disagreements": [k for k in common if a[k] != b[k]]}
    return result


if __name__ == "__main__":
    main()
