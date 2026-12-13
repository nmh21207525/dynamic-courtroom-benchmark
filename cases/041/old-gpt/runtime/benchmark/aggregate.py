"""Build coverage and common-valid-set statistics without zero-filling exclusions."""
from __future__ import annotations

import json
from pathlib import Path

from freeze import ROOT, verify
from continuation import run_fingerprint

CASE_IDS = ('015', '016', '017', '018', '019', '020', '038', '041', '042', '069', '070', '071')


def load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def request_evidence(case, version):
    """Count only this frozen run's recorded transport attempts and responses."""
    attempts, responses, rejections = set(), set(), set()
    for run_name in ("gpt_r1", "seed_r1"):
        run = case / "runs" / run_name
        config = load(run / "run_config.json")
        if config.get("mock") is not False or config.get("content_fingerprint") != run_fingerprint(run, version):
            continue
        path = run / "call_attempts.jsonl"
        for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else ():
            record = json.loads(line)
            request_hash = record.get("request_hash", "")
            if (not isinstance(request_hash, str) or len(request_hash) != 64 or
                    any(c not in "0123456789abcdef" for c in request_hash) or
                    type(record.get("attempt")) is not int or record["attempt"] < 1 or
                    record.get("provider") not in {"packy", "ark"}):
                continue
            identity = (run_name, request_hash, record["attempt"])
            received = record.get("provider_response_received") is True or record.get("ok") is True
            dispatched = record.get("dispatch_attempted") is True or received
            if dispatched:
                attempts.add(identity)
            if received:
                responses.add(identity)
            if received and record.get("ok") is False and record.get("error_code") == "provider_blocked":
                rejections.add(identity)
    return {"transport_attempts": len(attempts), "provider_responses": len(responses),
            "actual_safety_rejections": len(rejections)}


def build(state: dict) -> dict:
    freeze = verify()
    cases = {}
    common = []
    by_lawyer = {"gpt": [], "seed": []}
    responded_cases, rejected_cases = [], []
    for case_id in CASE_IDS:
        row = state["cases"][case_id]
        exclusion = load(ROOT / "runtime_state" / "exclusions" / (case_id + ".json"))
        excluded = exclusion if exclusion.get("status") in {"skipped_risk", "provider_blocked"} else {}
        status = excluded.get("status", row["status"])
        evidence = request_evidence(ROOT / "cases" / case_id, freeze["version"]) if not state.get("mock") else {
            "transport_attempts": 0, "provider_responses": 0, "actual_safety_rejections": 0}
        if evidence["provider_responses"]:
            responded_cases.append(case_id)
        if evidence["actual_safety_rejections"]:
            rejected_cases.append(case_id)
        result = {
            "status": status,
            "score": None,
            "exclude_from_aggregate": True,
            "reason": excluded.get("reason", row.get("reason")),
            "provider_scope": excluded.get("provenance", {}).get("restriction_scope",
                excluded.get("scope", excluded.get("provider_scope", row.get("provider_scope")))),
            "request_evidence": evidence,
            "formal_evaluation_completed": False,
        }
        matrix_path = ROOT / "cases" / case_id / "formal_scores" / "four-scores.json"
        if (status in {"completed", "agent_failure"} and
                matrix_path.is_file() and not state.get("mock")):
            from deliver import verify_formal_case
            try:
                matrix = verify_formal_case(ROOT / "cases" / case_id, freeze["version"])
            except (ValueError, RuntimeError, KeyError, OSError) as error:
                result["verification_error"] = type(error).__name__
            else:
                result["score"] = matrix["scores"]
                result["exclude_from_aggregate"] = False
                result["formal_evaluation_completed"] = True
                common.append(case_id)
                for lawyer in by_lawyer:
                    values = [item["percent"] for item in matrix["scores"] if item["lawyer"] == lawyer]
                    by_lawyer[lawyer].append(sum(values) / len(values))
        cases[case_id] = result
    count = len(CASE_IDS)
    risk = sum(row["status"] == "skipped_risk" for row in cases.values())
    blocked = sum(row["status"] == "provider_blocked" for row in cases.values())
    result = {
        "schema": "court-fresh7-aggregate-v2",
        "freeze_version": freeze["version"],
        "mock": bool(state.get("mock")),
        "cases": cases,
        "common_valid_cases": common,
        "risk_exclusion_rate": risk / count,
        "provider_blocked_coverage_rate": blocked / count,
        "provider_rejection_rate": len(rejected_cases) / len(responded_cases) if responded_cases else None,
        "provider_rejection_denominator": "cases_with_a_provider_response_in_this_frozen_batch",
        "provider_response_case_count": len(responded_cases),
        "provider_rejection_case_count": len(rejected_cases),
        "provider_response_cases": responded_cases,
        "provider_rejection_cases": rejected_cases,
        "actual_safety_rejection_count": sum(row["request_evidence"]["actual_safety_rejections"] for row in cases.values()),
        "formal_evaluation_completed_count": len(common),
        "formal_score_combinations_completed": 4 * len(common),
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
