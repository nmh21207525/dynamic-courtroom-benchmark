"""Build auditable result ZIPs without mixing mock and formal records."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import zipfile
from pathlib import Path

from freeze import ROOT, verify

EXCLUSION_STATUSES = {"skipped_risk", "provider_blocked"}


def load(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def verify_formal_case(case: Path, version: str) -> dict:
    from engine.journal import Journal
    from scoring import formal
    from scoring.formal import RUNS
    from engine.run_lineage import verify_run_version
    case = case.resolve()
    expected_scores = []
    for run_name in RUNS:
        run = case / "runs" / run_name
        for name in ("run_config.json", "summary.json", "author_events.jsonl", "model_io.jsonl",
                     "call_attempts.jsonl", "quality_usage_ledger.jsonl", "formal_scores/binding.json"):
            path = run / name
            if not path.is_file() or not path.stat().st_size:
                raise RuntimeError("formal_delivery_required_record_missing:" + run_name + "/" + name)
        if not any((run / name).is_file() for name in ("state.json", "engine_state.json")):
            raise RuntimeError("formal_delivery_state_missing:" + run_name)
        config, summary = load(run / "run_config.json"), load(run / "summary.json")
        verify_run_version(run, version)
        if (config.get("mock") is not False or
                summary.get("mock") is not False or summary.get("status") not in {"completed", "agent_failure"}):
            raise RuntimeError("formal_delivery_run_identity_or_completion_invalid:" + run_name)
        journal = Journal(run / "author_events.jsonl")
        if not journal.entries or not journal.verify():
            raise RuntimeError("formal_delivery_journal_invalid:" + run_name)
        snapshot = formal._snapshot(case, run)
        if snapshot["mock"] or not snapshot["eligible"]:
            raise RuntimeError("formal_delivery_completion_unverified:" + run_name)
        out = run / "formal_scores"
        saved_summary = load(out / "summary.json")
        if (load(out / "binding.json") != snapshot["binding"] or
                saved_summary.get("status") != "completed" or saved_summary.get("mock") is not False or
                saved_summary.get("score_mode") != "combined_rubric"):
            raise RuntimeError("formal_delivery_grade_binding_invalid:" + run_name)
        for name in formal.GRADERS:
            accepted, severe, history, proofs, issues, pending = formal._accepted(
                out, snapshot["binding_sha256"], name, snapshot)
            if (pending or issues or set(accepted) != {item["id"] for item in snapshot["subjective"]}
                    or (snapshot["subjective"] and not proofs)):
                raise RuntimeError("formal_delivery_grader_proof_invalid:" + run_name + "/" + name)
            total = formal._total(snapshot, {"items": [accepted[item["id"]] for item in snapshot["subjective"]],
                                           "severe_errors": list(severe.values())}, "combined_rubric")
            if (total["status"] != "completed" or total["percent"] is None or
                    total != saved_summary.get("graders", {}).get(name)):
                raise RuntimeError("formal_delivery_total_invalid:" + run_name + "/" + name)
            expected_scores.append({"run": run_name, "lawyer": run_name.split("_")[0], "grader": name,
                                    "binding_sha256": snapshot["binding_sha256"], **total})
    saved = load(case / "formal_scores/four-scores.json")
    if not saved:
        raise RuntimeError("formal_delivery_matrix_missing")
    matrix = {"protocol": formal.PROTOCOL, "score_mode": "combined_rubric", "case_id": case.name,
              "mock": False, "status": "four_scores_verified", "scores": expected_scores, "runs": list(RUNS)}
    matrix["matrix_sha256"] = formal.digest(matrix)
    if matrix != saved:
        raise RuntimeError("formal_delivery_matrix_changed")
    if {(row["lawyer"], row["grader"]) for row in matrix["scores"]} != {
            (lawyer, grader) for lawyer in ("gpt", "seed") for grader in ("gpt", "seed")}:
        raise RuntimeError("formal_delivery_four_combinations_invalid")
    return matrix


def verify_archive(path: Path) -> dict:
    with zipfile.ZipFile(path) as bundle:
        names = bundle.namelist()
        if len(set(names)) != len(names) or bundle.testzip() is not None:
            raise RuntimeError("delivery_zip_verification_failed")
        manifest = json.loads(bundle.read("DELIVERY_MANIFEST.json"))
        if set(names) != set(manifest["files"]) | {"DELIVERY_MANIFEST.json"}:
            raise RuntimeError("delivery_zip_file_set_changed")
        for name, expected in manifest["files"].items():
            if hashlib.sha256(bundle.read(name)).hexdigest() != expected:
                raise RuntimeError("delivery_zip_hash_mismatch")
        return manifest


def exclusion_evidence(case_id: str, exclusion: dict) -> dict:
    sources = []
    allowed = {"provider", "status", "reason", "scope", "safety_scope", "provider_scope", "origin",
               "evidence_sha256", "recorded_epoch", "sampled_epoch", "external_model_requests",
               "credential_restriction_confirmed", "account_restriction_confirmed", "reinstatement_verified",
               "credential_binding_verified", "account_binding_verified", "current_credential_verified",
               "restriction_scope", "diagnostic_sha256"}
    def safe_summary(original):
        summary = {key: value for key, value in original.items()
                   if key in allowed and isinstance(value, (str, int, float, bool, type(None)))}
        for key, value in list(summary.items()):
            if isinstance(value, str):
                summary[key] = re.sub(r"(?i)\b(?:sk-|ark-)[A-Za-z0-9_-]+|Bearer\s+\S+", "[REDACTED]", value)
        return summary
    paths = [ROOT / "runtime_state" / name for name in
             ("historical-safety-evidence.json", "historical-safety-import.json")]
    paths.extend(ROOT / "runtime_state/account_holds" / (provider + ".json") for provider in ("packy", "ark"))
    for path in paths:
        if not path.is_file():
            continue
        original = load(path)
        summary = safe_summary(original)
        provenance = original.get("provenance", {})
        if isinstance(provenance, dict):
            summary["provenance"] = safe_summary(provenance)
        markers = original.get("reconciliation", {}).get("provider_error_markers", {})
        summary["provider_error_markers"] = {key: value for key, value in markers.items()
            if key in {"account_disabled", "credential_disabled", "content_violation", "safety_policy",
                       "authentication_invalid", "negated_safety_reason"} and type(value) is bool}
        sources.append({"source": path.relative_to(ROOT).as_posix(), "source_sha256": digest(path),
                        "redacted_summary": summary})
    provenance = exclusion.get("provenance", {})
    return {"case_id": case_id, "origin": provenance.get("origin", exclusion.get("origin", "persistent_exclusion")),
            "provider_scope": provenance.get("restriction_scope", exclusion.get("scope", exclusion.get("provider_scope", "unverified"))),
            "provenance": safe_summary(provenance),
            "account_restriction_confirmed": provenance.get("account_restriction_confirmed", exclusion.get("account_restriction_confirmed")) is True,
            "credential_binding_verified": exclusion.get("credential_binding_verified") is True,
            "source_evidence": sources}


def under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def package_case(case_id: str, mock: bool, conclusion=None) -> dict:
    freeze = verify()
    case = ROOT / "cases" / case_id
    source = case / ("offline_tests" if mock else "runs")
    screening = ROOT / "screening" / "manifest.json"
    runtime_exclusion = ROOT / "runtime_state" / "exclusions" / f"{case_id}.json"
    exclusion = load(runtime_exclusion)
    screen = load(screening).get("cases", {}).get(case_id, {})
    if exclusion.get("status") not in EXCLUSION_STATUSES and screen.get("status") in EXCLUSION_STATUSES:
        exclusion = screen
    row = dict(conclusion) if conclusion is not None else load(ROOT / "runtime_state/batch.json").get("cases", {}).get(case_id, {})
    status = exclusion.get("status", row.get("status", "not_started"))
    excluded = status in EXCLUSION_STATUSES
    matrix = None
    if not mock and not excluded and (row.get("status") in {"completed", "agent_failure"}
                                     or (case / "formal_scores/four-scores.json").is_file()):
        matrix = verify_formal_case(case, freeze["version"])
        status = row.get("status", "completed")
    kind = "offline_test" if mock else "exclusion_audit" if excluded else "formal_scores" if matrix else "incomplete_audit"
    label = kind.replace("_", "-")
    destination = ROOT / ("exclusion_results" if kind == "exclusion_audit" else "formal_results") / freeze["version"] / case_id
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / f"CourtFresh7-{case_id}-{label}-{freeze['version'][:12]}.zip"
    files = []
    for path in sorted(source.rglob("*")) if source.exists() else []:
        if path.is_file() and "call_cache" not in path.parts:
            files.append(path)
    if matrix:
        scores = case / "formal_scores"
        files.extend(path for path in sorted(scores.rglob("*")) if path.is_file())
        from scoring.formal import _verify_proof
        for grading in sorted(source.glob("*/formal_scores/grader_*.json")):
            run = grading.parent.parent.resolve()
            record = json.loads(grading.read_text(encoding="utf-8"))
            for proof in record.get("receipts", []):
                _verify_proof(run, proof)
                files.append(run / "call_cache" / (proof["request_hash"] + ".json"))
        # Reproduction includes the actual frozen code, not only a manifest.
        from engine.run_lineage import verify_run_version
        versions = {freeze['version']}
        for run_name in ('gpt_r1', 'seed_r1'):
            versions.add(verify_run_version(source / run_name, freeze['version'])['execution_freeze'])
            migration = load(source / run_name / 'recovery_provenance/migration.json')
            if migration.get('source_freeze'):
                versions.add(migration['source_freeze'])
        for version in versions:
            code = ROOT / 'runtime_state/source_archives' / (version + '.zip')
            if not code.is_file():
                raise RuntimeError('frozen_source_archive_missing:' + version)
            with zipfile.ZipFile(code) as original:
                origin = json.loads(original.read('DynamicCourtroomLegalBenchmark/freeze/manifest.json'))
                if origin['version'] != version or original.testzip() is not None:
                    raise RuntimeError('frozen_source_archive_invalid')
                for name, expected in origin['files'].items():
                    if hashlib.sha256(original.read('DynamicCourtroomLegalBenchmark/' + name)).hexdigest() != expected:
                        raise RuntimeError('frozen_source_archive_content_changed:' + name)
            files.append(code)
    files.extend(path for path in (screening, runtime_exclusion, ROOT / "freeze" / "manifest.json") if path.is_file())
    conclusion = {"status": status, "reason": exclusion.get("reason", row.get("reason")),
                  "delivery_kind": kind, "formal_evaluation_completed": matrix is not None,
                  "score": matrix["scores"] if matrix else None, "exclude_from_aggregate": matrix is None,
                  "formal_score_combinations_completed": 4 if matrix else 0,
                  "provider_scope": exclusion.get("provenance", {}).get("restriction_scope",
                      exclusion.get("scope", exclusion.get("provider_scope", row.get("provider_scope"))))}
    manifest = {
        "case_id": case_id,
        "mode": label,
        "freeze_version": freeze["version"],
        "created_epoch": time.time(),
        **conclusion,
        "terminal_conclusion": conclusion,
        "files": {},
    }
    if matrix:
        from scoring.formal import _snapshot
        manifest['run_outcomes'] = {}
        for run_name in ('gpt_r1', 'seed_r1'):
            snap = _snapshot(case, source / run_name)
            manifest['run_outcomes'][run_name] = {
                **verify_run_version(source / run_name, freeze['version']),
                'normal_court_completed': bool(snap['completion'].get('complete')),
                'court_early_failure': snap['early_termination'] is not None,
                'early_termination': snap['early_termination'], 'dual_scoring_completed': True}
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in sorted(set(files)):
            if under(path, case):
                name = "case/" + path.relative_to(case).as_posix()
            else:
                name = "audit/" + path.relative_to(ROOT).as_posix()
            bundle.write(path, name)
            manifest["files"][name] = digest(path)
        if excluded:
            encoded = json.dumps(exclusion_evidence(case_id, exclusion), ensure_ascii=False,
                                 sort_keys=True, indent=2).encode("utf-8") + b"\n"
            name = "audit/exclusion_evidence.json"
            bundle.writestr(name, encoded)
            manifest["files"][name] = hashlib.sha256(encoded).hexdigest()
        encoded = json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"
        bundle.writestr("DELIVERY_MANIFEST.json", encoded)
    verify_archive(archive)
    record = {**manifest, "archive": str(archive), "archive_sha256": digest(archive), "zip_verified": True}
    temporary = destination / "delivery.json.tmp"
    temporary.write_text(json.dumps(record, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    os.replace(str(temporary), str(destination / "delivery.json"))
    return record
