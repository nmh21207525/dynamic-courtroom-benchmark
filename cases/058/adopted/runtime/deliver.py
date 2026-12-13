"""Build auditable result ZIPs without mixing mock and formal records."""
from __future__ import annotations

import hashlib
import json
import tempfile
import time
import zipfile
from pathlib import Path

from freeze import ROOT, verify
from risk_gate import atomic, effective_hold


SUCCESS = {"completed", "agent_failure"}
BLOCKERS = {"skipped_risk", "provider_blocked", "blocked_history", "blocked_dependency", "reconciliation_required"}
FAILURES = {"grading_failure", "environment_failure", "delivery_failure"}
RUNS = ("gpt_r1", "seed_r1")
REASONS = {
    "fresh8_credential_entry_missing", "service_check_pending_reconciliation", "local_service_binding_unverified",
    "service_account_restricted", "service_credential_disabled", "service_check_safety_refusal",
    "service_authentication_failed", "service_http_error", "service_check_delivery_unknown",
    "service_receipt_unverified", "service_check_stopped",
    "formal_service_binding_unverified", "formal_content_review_pending", "prior_gpt_timeout_unreconciled",
    "provider_token_disabled", "provider_authentication_failed", "unclassified_prior_provider_hold",
    "unclassified_prior_case_hold", "unclassified_prior_credential_hold",
    "provider_account_hold", "provider_safety_refusal", "explicit_provider_safety_refusal",
    "account_level_safety_restriction", "provider_rejection", "packy_account_provider_blocked",
    "historical_account_token_disabled_after_content_policy_rejection",
    "modern_source_material_contains_identifier_patterns_and_requires_independent_review",
    "case_identity_unavailable", "screening_manifest_unavailable", "screening_record_unavailable",
    "screening_not_approved", "dynamic_sexual_minor", "dynamic_self_harm_method",
    "dynamic_weapon_construction", "dynamic_credential_material",
    "historical_ownership_not_verified", "historical_ownership_not_cleared", "formal_credentials_unavailable",
    "protected_file_is_symlink", "protected_file_permissions_invalid", "credential_directory_permissions_invalid",
    "protected_credentials_unavailable", "unknown_dispatch_requires_reconciliation",
    "formal_grading_incomplete", "case_state_unreadable", "worker_start_failed", "worker_outcome_invalid",
    "delivery_verification_failed", "ScoreBindingChanged", "ScoringRepairStalled", "FormalScoringError",
    "ProtocolValidationStalled", "ActionError",
    "RuntimeError", "ValueError", "OSError", "JSONDecodeError",
}


def under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def stream_digest(stream) -> str:
    value = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        value.update(block)
    return value.hexdigest()


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return stream_digest(stream)


def archived_outcome(row: dict) -> dict:
    status = row.get("status")
    if status not in SUCCESS | BLOCKERS | FAILURES:
        raise ValueError("delivery_requires_case_conclusion")
    reason = row.get("reason")
    if status in SUCCESS:
        return {"status": status, "reason": None}
    return {"status": status, "reason": reason if isinstance(reason, str) and reason in REASONS else status,
            "score": None}


def saved_outcome(case: Path, mock: bool, version: str) -> dict:
    state_path = ROOT / "runtime_state" / "batch.json"
    if state_path.is_file():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if state.get("freeze_version") == version and state.get("mock") is mock and case.name in state.get("cases", {}):
            return state["cases"][case.name]
    source = case / ("offline_tests" if mock else "runs")
    completed = {}
    for name in RUNS:
        path = source / name / "formal_scores" / ("mock-summary.json" if mock else "summary.json")
        if path.is_file() and json.loads(path.read_text(encoding="utf-8")).get("status") == ("mock_not_formal" if mock else "completed"):
            completed[name] = {"status": "completed"}
    if completed and set(completed) == {name for name in RUNS if (source / name).exists()}:
        return {"status": "completed", "tasks": completed}
    exclusion = ROOT / "runtime_state" / "exclusions" / (case.name + ".json")
    if exclusion.is_file():
        record = json.loads(exclusion.read_text(encoding="utf-8"))
        if record["case_id"] == case.name and record["status"] in {"provider_blocked", "skipped_risk"}:
            return record
    screening = ROOT / "screening" / "manifest.json"
    if screening.is_file():
        row = json.loads(screening.read_text(encoding="utf-8")).get("cases", {}).get(case.name, {})
        if row.get("status") in {"skipped_risk", "provider_blocked"}:
            return row
    for provider in ("packy", "ark") if not mock else ():
        hold = effective_hold(case.name, provider, root=ROOT)
        if hold:
            return hold
    raise ValueError("delivery_requires_case_conclusion")


def verify_archive(archive: Path, expected: dict) -> None:
    with zipfile.ZipFile(archive) as bundle:
        names = bundle.namelist()
        if (len(names) != len(set(names)) or set(names) != set(expected["files"]) | {"DELIVERY_MANIFEST.json"}
                or json.loads(bundle.read("DELIVERY_MANIFEST.json")) != expected):
            raise ValueError("delivery_manifest_mismatch")
        for name, checksum in expected["files"].items():
            with bundle.open(name) as member:
                if stream_digest(member) != checksum:
                    raise ValueError("delivery_member_checksum_mismatch")


def verify_delivery(sidecar: Path) -> dict:
    sidecar = Path(sidecar)
    record = json.loads(sidecar.read_text(encoding="utf-8"))
    archive = sidecar.parent / Path(record["archive"]).name
    if record["zip_verified"] is not True or digest(archive) != record["archive_sha256"]:
        raise ValueError("delivery_archive_checksum_mismatch")
    expected = {key: value for key, value in record.items() if key not in {"archive", "archive_sha256", "zip_verified"}}
    verify_archive(archive, expected)
    return record


def package_case(case_id: str, mock: bool, *, outcome: dict = None) -> dict:
    freeze = verify()
    case = ROOT / "cases" / case_id
    source = case / ("offline_tests" if mock else "runs")
    destination = ROOT / "formal_results" / freeze["version"] / case_id
    destination.mkdir(parents=True, exist_ok=True)
    row = outcome if outcome is not None else saved_outcome(case, mock, freeze["version"])
    conclusion = archived_outcome(row)
    success = conclusion["status"] in SUCCESS
    kind = ("offline_test" if mock else "formal_result") if success else (
        "blocker" if conclusion["status"] in BLOCKERS else "failure")
    label = "offline-test" if mock else "formal"
    selected = tuple(name for name in RUNS if name in row.get("tasks", RUNS))
    tasks = row.get("tasks", {})
    if tasks:
        conclusion["tasks"] = {name: archived_outcome(tasks[name]) for name in selected
                               if tasks[name].get("status") in SUCCESS | BLOCKERS | FAILURES}
    files = []
    for run_name in selected if success else ():
        files.extend(path for path in (source / run_name).rglob("*") if path.is_file() and "call_cache" not in path.parts)
    if success and not mock:
        scores = case / "formal_scores"
        if not selected:
            raise ValueError("delivery_no_selected_session")
        if set(selected) == set(RUNS):
            matrix = json.loads((scores / "four-scores.json").read_text(encoding="utf-8"))
            if matrix.get("status") != "four_scores_verified" or len(matrix.get("scores", [])) != 4:
                raise ValueError("delivery_missing_four_scores")
            files.extend(path for path in scores.rglob("*") if path.is_file())
        from scoring.formal import GRADERS, _verify_proof
        for name in selected:
            run = source / name
            grading = run / "formal_scores"
            summary = json.loads((grading / "summary.json").read_text(encoding="utf-8"))
            if summary.get("status") != "completed" or summary.get("mock") is not False:
                raise ValueError("delivery_missing_session_scores")
            for grader in GRADERS:
                record = json.loads((grading / ("grader_" + grader + ".json")).read_text(encoding="utf-8"))
                if (record.get("status") != "completed" or record.get("mock") is not False
                        or not isinstance(record.get("receipts"), list)
                        or (record.get("items") and not record["receipts"])):
                    raise ValueError("delivery_missing_grader_receipts")
                for proof in record["receipts"]:
                    _verify_proof(run, proof)
                    files.append(run / "call_cache" / (proof["request_hash"] + ".json"))
    screening = ROOT / "screening" / "manifest.json"
    files.extend(path for path in (screening, ROOT / "freeze" / "manifest.json") if path.is_file())
    manifest = {
        "case_id": case_id,
        "mode": label,
        "artifact_kind": kind,
        "outcome": conclusion,
        "freeze_version": freeze["version"],
        "created_epoch": time.time(),
        "files": {},
    }
    with tempfile.TemporaryDirectory(dir=destination) as stage:
        staged = Path(stage) / "delivery.zip"
        with zipfile.ZipFile(staged, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
            for path in sorted(set(files)):
                if path.resolve() != path:
                    raise ValueError("delivery_symlink_disallowed")
                if under(path, case):
                    name = "case/" + path.relative_to(case).as_posix()
                else:
                    name = "audit/" + path.relative_to(ROOT).as_posix()
                bundle.write(path, name)
                manifest["files"][name] = digest(path)
            encoded = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"
            bundle.writestr("DELIVERY_MANIFEST.json", encoded)
        verify_archive(staged, manifest)
        checksum = digest(staged)
        archive = destination / f"CourtDec6Fresh8-{case_id}-{label}-{kind}-{freeze['version'][:12]}-{checksum}.zip"
        staged.replace(archive)
        record = {**manifest, "archive": str(archive), "archive_sha256": checksum, "zip_verified": True}
        atomic(destination / "delivery.json", record)
    return record
