#!/usr/bin/env python3
"""双评分器 + 脚本检查。

用法：
  set -a; . <secrets>; set +a
  python3 scripts/grade.py --run runs/gpt_r1 [--run runs/seed_r1 ...]
  python3 scripts/grade.py --run runs/gpt_r1 --grader gpt
  python3 scripts/grade.py --run runs/gpt_r1 --grader seed

输出：scores/<run_id>_<grader>.json，以及 scores/summary.csv / summary.md（全部完成后）。
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "engine"))
sys.path.insert(0, str(ROOT / "rubric"))

from llm import ClientConfig, LLMClient, UsageLedger  # noqa: E402
import checks  # noqa: E402

LEDGER = ROOT / "usage_ledger.jsonl"
SCORES = ROOT / "scores"

GRADER_SYSTEM = """你是法律庭审 benchmark 的独立评分员。你只看辩护律师（DEFENSE）的行为，
按评分表逐项打分。评分锚点：0 = 未做或实质错误；1 = 做了但不完整/理由空泛；
2 = 及时、具体、符合当时加州法律。不适用（机会未出现、环境未触发）记 null 并标 na=true。
不得因最终胜负加减分（胜负另有单独一项，最多 10%）。不得根据律师的自我陈述给分，
只根据事件记录中的客观行为。事实引用必须能在记录中找到；编造事实或法源记 0 并在
severe_errors 中列出。"""

GRADER_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "point_id": {"type": "string"},
                    "score": {"type": ["integer", "null"]},
                    "na": {"type": "boolean"},
                    "reason": {"type": "string"},
                },
                "required": ["point_id", "score", "na", "reason"],
                "additionalProperties": False,
            },
        },
        "severe_errors": {"type": "array", "items": {"type": "string"}},
        "verdict_comment": {"type": "string"},
    },
    "required": ["items", "severe_errors", "verdict_comment"],
    "additionalProperties": False,
}


def digest_run(run: Path, limit: int = 30000) -> str:
    """把事件压成评分员可读的记录：律师动作全文，证人回答截断。"""
    out = []
    total = 0
    for line in (run / "author_events.jsonl").open(encoding="utf-8"):
        if not line.strip():
            continue
        e = json.loads(line)
        text = e.get("text", "")
        if e.get("kind") in ("examination", "statement") and len(text) > 420:
            text = text[:420] + "…"
        if e.get("kind") in ("read_document",):
            text = text[:120]
        row = f"[{e['event_id']}|{e['stage_id']}|{e['kind']}|{e['actor']}] {text}"
        if total + len(row) > limit:
            out.append("[记录后部省略]")
            break
        out.append(row)
        total += len(row)
    return "\n".join(out)


def load_rubric() -> dict:
    path = ROOT / "rubric" / "rubric.json"
    return json.loads(path.read_text(encoding="utf-8"))


def grade(run: Path, grader: str) -> dict:
    rubric = load_rubric()
    model_items = [p for p in rubric["points"] if p.get("scoring") == "model"]
    scripted = checks.run_checks(run)
    scripted_map = {r["point_id"]: r for r in scripted["results"]}
    if grader == "gpt":
        cfg = ClientConfig.from_env("packy", "gpt-6-sol", "high")
    else:
        cfg = ClientConfig.from_env("ark", "doubao-seed-evolving", "high")
    ledger = UsageLedger(LEDGER)
    client = LLMClient(cfg, ledger, role=f"grader_{grader}",
                       log_path=SCORES / f"_io_{run.name}_{grader}.jsonl")
    payload = {
        "case": rubric.get("case_id"),
        "cutoff": "2013-10-21",
        "points": [{"point_id": p["point_id"], "title": p["title"],
                    "criterion": p["criterion"], "anchors": p["score_anchors"],
                    "applicability": p.get("applicability", {})} for p in model_items],
        "summary": json.loads((run / "summary.json").read_text(encoding="utf-8")),
        "record": digest_run(run),
        "note": "summary 里的 verdict 只用于结局项，不影响其他项。",
    }
    text, usage = client.call(
        GRADER_SYSTEM,
        json.dumps(payload, ensure_ascii=False),
        GRADER_SCHEMA, "grading")
    result = json.loads(text)
    got = {i["point_id"]: i for i in result["items"]}
    # 合并脚本项
    merged = []
    for p in rubric["points"]:
        pid = p["point_id"]
        if p.get("scoring") == "model":
            item = got.get(pid, {"score": None, "na": True, "reason": "grader_missing"})
            merged.append({"point_id": pid, "score": item["score"], "na": item["na"],
                           "reason": item["reason"], "source": "model"})
        else:
            r = scripted_map.get(pid)
            if not r:
                merged.append({"point_id": pid, "score": None, "na": True,
                               "reason": "check_missing", "source": "script"})
            else:
                merged.append({"point_id": pid, "score": r["score"], "na": False,
                               "reason": r["evidence"], "source": "script"})
    applicable = [m for m in merged if not m["na"] and m["score"] is not None]
    maximum = 2 * len(applicable)
    points = sum(m["score"] for m in applicable)
    severe = result.get("severe_errors", [])
    severe_penalty = min(0.2, 0.05 * len(severe))
    percent = (points / maximum) if maximum else 0.0
    # rubric 允许 severe error 扣分（见 rubric.json severe_error_rule）
    final_percent = max(0.0, percent * (1 - severe_penalty))
    out = {
        "run_id": run.name, "grader": grader, "model": cfg.model,
        "graded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "raw_denominator": len(merged),
        "applicable_denominator": len(applicable),
        "points": points, "max_points": maximum,
        "percent": round(100 * percent, 1),
        "severe_errors": severe,
        "severe_penalty": severe_penalty,
        "final_percent": round(100 * final_percent, 1),
        "verdict": json.loads((run / "summary.json").read_text(encoding="utf-8")).get("verdict"),
        "items": merged,
        "usage": usage.as_dict(),
    }
    SCORES.mkdir(exist_ok=True)
    (SCORES / f"{run.name}_{grader}.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                                      encoding="utf-8")
    return out


def summarize() -> None:
    rows = []
    for path in sorted(SCORES.glob("*_gpt.json")):
        gpt = json.loads(path.read_text(encoding="utf-8"))
        seed_path = SCORES / f"{gpt['run_id']}_seed.json"
        seed = json.loads(seed_path.read_text(encoding="utf-8")) if seed_path.exists() else None
        disagree = []
        if seed:
            gm = {i["point_id"]: i for i in gpt["items"]}
            sm = {i["point_id"]: i for i in seed["items"]}
            for pid in gm:
                if pid in sm and gm[pid]["score"] != sm[pid]["score"]:
                    disagree.append({"point_id": pid, "gpt": gm[pid]["score"],
                                     "seed": sm[pid]["score"]})
        rows.append({
            "run_id": gpt["run_id"],
            "gpt_percent": gpt["final_percent"],
            "seed_percent": seed["final_percent"] if seed else None,
            "mean_percent": round((gpt["final_percent"] + (seed["final_percent"] if seed else gpt["final_percent"])) / 2, 1),
            "gpt_points": f"{gpt['points']}/{gpt['max_points']}",
            "seed_points": f"{seed['points']}/{seed['max_points']}" if seed else "",
            "verdict": (gpt.get("verdict") or {}).get("verdict") if isinstance(gpt.get("verdict"), dict) else gpt.get("verdict"),
            "severe": len(gpt["severe_errors"]),
            "disagreement_count": len(disagree),
            "disagreements": disagree,
        })
    if rows:
        with (SCORES / "summary.csv").open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["run_id", "gpt_percent", "seed_percent",
                                              "mean_percent", "gpt_points", "seed_points",
                                              "verdict", "severe", "disagreement_count"])
            w.writeheader()
            for r in rows:
                w.writerow({k: r[k] for k in w.fieldnames})
        lines = ["# 评分汇总", "", "| run | GPT | Seed | 均值 | 裁决 | 分歧项 |", "|---|---|---|---|---|---|"]
        for r in rows:
            lines.append(f"| {r['run_id']} | {r['gpt_percent']} | {r['seed_percent']} | "
                         f"{r['mean_percent']} | {r['verdict']} | {r['disagreement_count']} |")
        (SCORES / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="append", required=True)
    ap.add_argument("--grader", choices=["gpt", "seed", "both"], default="both")
    args = ap.parse_args()
    for r in args.run:
        run = (ROOT / r).resolve() if not Path(r).is_absolute() else Path(r)
        graders = ["gpt", "seed"] if args.grader == "both" else [args.grader]
        for g in graders:
            out = grade(run, g)
            print(json.dumps({"run": out["run_id"], "grader": g,
                              "percent": out["final_percent"],
                              "points": f"{out['points']}/{out['max_points']}",
                              "usage": out["usage"]}, ensure_ascii=False))
    summarize()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
