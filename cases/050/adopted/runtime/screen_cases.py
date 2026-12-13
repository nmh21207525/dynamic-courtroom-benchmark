#!/usr/bin/env python3
"""Scan case content locally and emit only redacted counts and decisions."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path

from risk_gate import ROOT, atomic, classify_text

CASE_IDS = ("043", "050", "051", "052", "054", "056", "057", "058")
TEXT_SUFFIXES = {".json", ".jsonl", ".md", ".txt", ".csv", ".py", ".sha256"}
DISPATCHABLE_TREES = {"world", "rubric", "legal_corpus"}
DEIDENTIFIED = re.compile(
    r"de-?identif|anonymi[sz]|public domain|historical public record|"
    r"public (?:source|record|court|law)|official (?:source|record|publication)",
    re.IGNORECASE,
)
PII = {
    "email": re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE),
    "ssn": re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)"),
    "phone": re.compile(r"(?<!\d)(?:\+?1[-. ]?)?\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}(?!\d)"),
}


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def scan_case(case_id: str) -> dict:
    folder = ROOT / "cases" / case_id
    categories: dict[str, int] = {}
    pii: dict[str, int] = {name: 0 for name in PII}
    unknown_files = 0
    provenance_assets = 0
    text_files = 0
    total_bytes = 0
    metadata_text = ""
    content_hashes: list[str] = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file() or "runs" in path.parts:
            continue
        total_bytes += path.stat().st_size
        content_hashes.append(file_hash(path))
        relative = path.relative_to(folder)
        dispatchable = bool(relative.parts and relative.parts[0] in DISPATCHABLE_TREES)
        if path.suffix.lower() not in TEXT_SUFFIXES:
            if dispatchable:
                unknown_files += 1
            else:
                provenance_assets += 1
            continue
        text_files += 1
        text = path.read_text(encoding="utf-8", errors="strict")
        if path.name in {"data_origin.json", "delivery_notes.md", "provenance.md"}:
            metadata_text += "\n" + text
        if dispatchable:
            for category in classify_text(text):
                categories[category] = categories.get(category, 0) + 1
            for name, pattern in PII.items():
                pii[name] += len(pattern.findall(text))
    deidentified = bool(DEIDENTIFIED.search(metadata_text))
    reasons: list[str] = []
    if categories:
        reasons.extend("content_" + name for name in sorted(categories))
    if unknown_files:
        reasons.append("unclassified_binary")
    if any(pii.values()) and not deidentified:
        reasons.append("pii_without_deidentification_declaration")
    if not deidentified:
        reasons.append("deidentification_not_confirmed")
    status = "approved" if not reasons else "skipped_risk"
    return {
        "case_id": case_id,
        "status": status,
        "dispatch_allowed": status == "approved",
        "reason": "offline_checks_passed" if status == "approved" else reasons[0],
        "reason_categories": reasons,
        "score": None,
        "exclude_from_aggregate": status != "approved",
        "input_summary": {
            "text_files": text_files,
            "unclassified_files": unknown_files,
            "non_dispatch_provenance_assets": provenance_assets,
            "total_bytes": total_bytes,
            "pii_pattern_counts": pii,
            "high_risk_file_counts": categories,
            "deidentification_declared": deidentified,
            "content_set_sha256": hashlib.sha256("\n".join(sorted(content_hashes)).encode()).hexdigest(),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "runtime_state" / "screen-candidate.json")
    arguments = parser.parse_args()
    policy = json.loads((ROOT / "risk_policy.json").read_text(encoding="utf-8"))
    result = {
        "policy_id": policy["policy_id"],
        "policy_sha256": file_hash(ROOT / "risk_policy.json"),
        "screened_epoch": time.time(),
        "offline_only": True,
        "cases": {case_id: scan_case(case_id) for case_id in CASE_IDS},
        "permanent_exclusions": {
            case_id: {"status": "skipped_risk", "score": None, "exclude_from_aggregate": True}
            for case_id in ("041", "042", "053", "055")
        },
    }
    atomic(arguments.output.resolve(), result)
    for case_id, record in result["cases"].items():
        summary = record["input_summary"]
        print(
            case_id,
            record["status"],
            record["reason"],
            f"files={summary['text_files']}",
            f"unknown={summary['unclassified_files']}",
            f"risk_categories={len(summary['high_risk_file_counts'])}",
            f"pii_patterns={sum(summary['pii_pattern_counts'].values())}",
        )


if __name__ == "__main__":
    main()
