"""Build coverage and common-valid-set statistics without zero-filling exclusions."""
from __future__ import annotations

import json
from pathlib import Path

from freeze import ROOT, verify

CASE_IDS = ("043", "050", "051", "052", "054", "056", "057", "058")


def build(state: dict) -> dict:
    freeze = verify()
    cases = {}
    common = []
    by_lawyer = {"gpt": [], "seed": []}
    for case_id in CASE_IDS:
        row = state["cases"][case_id]
        result = {
            "status": row["status"],
            "score": None,
            "exclude_from_aggregate": True,
            "reason": row.get("reason"),
        }
        matrix_path = ROOT / "cases" / case_id / "formal_scores" / "four-scores.json"
        if (row["status"] in {"completed", "agent_failure"} and
                set(state.get("selected_runs", ("gpt_r1", "seed_r1"))) == {"gpt_r1", "seed_r1"} and
                matrix_path.is_file() and not state.get("mock")):
            matrix = json.loads(matrix_path.read_text(encoding="utf-8"))
            if matrix.get("status") == "four_scores_verified" and len(matrix.get("scores", [])) == 4:
                result["score"] = matrix["scores"]
                result["exclude_from_aggregate"] = False
                common.append(case_id)
                for lawyer in by_lawyer:
                    values = [item["percent"] for item in matrix["scores"] if item["lawyer"] == lawyer]
                    by_lawyer[lawyer].append(sum(values) / len(values))
        cases[case_id] = result
    count = len(CASE_IDS)
    risk = sum(row["status"] == "skipped_risk" for row in cases.values())
    rejected = sum(row["status"] == "provider_blocked" for row in cases.values())
    result = {
        "schema": "court-dec6-fresh8-aggregate-v1",
        "freeze_version": freeze["version"],
        "mock": bool(state.get("mock")),
        "cases": cases,
        "common_valid_cases": common,
        "risk_exclusion_rate": risk / count,
        "provider_rejection_rate": rejected / count,
        "effective_evaluation_coverage": len(common) / count,
        "comparison": {
            lawyer: {"mean_percent": (sum(values) / len(values) if values else None), "cases": len(values)}
            for lawyer, values in by_lawyer.items()
        },
    }
    destination = ROOT / "formal_results" / freeze["version"] / "aggregate.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return result
