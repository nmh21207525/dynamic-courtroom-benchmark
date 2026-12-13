"""Prepare the seven previously handed-off cases for the authorized independent experiment."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import tempfile

from freeze import ROOT, verify
import install_cutover as cutover


PREVIOUS = "bf77e4461eafcdb8cd0b8ca42a85f31e943cd5f4ed990994efac1592b3a168a2"
EXPERIMENT = "CourtDec6Fresh8-20261208-formal-v2"
REFERENCE = "Operator instruction for CourtDec6Fresh8 dated 2026-12-08, sections 2–4: formal API processing of the seven released historical cases, both lawyers and both graders."


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def screening_decision(case_id, files, screening, public, scanned):
    cutover.require(case_id in cutover.CASE_IDS, "outside_authorized_scope")
    summary = scanned["input_summary"]
    cutover.require(screening["status"] == "approved_offline_content_only"
                    and screening["content_allowed_after_gates"] is True
                    and public["public_historical"] is True and public["modern_case"] is False
                    and public["email_pattern_count"] == public["ssn_pattern_count"] == 0
                    and summary["unclassified_files"] == 0 and not summary["high_risk_file_counts"]
                    and not any(summary["pii_pattern_counts"].values())
                    and set(scanned["reason_categories"]) <= {"deidentification_not_confirmed"},
                    "screening_or_case_scope_changed")
    prefix = f"cases/{case_id}/"
    hashes = sorted(value for name, value in files.items() if name.startswith(prefix))
    content_hash = hashlib.sha256("\n".join(hashes).encode()).hexdigest()
    cutover.require(hashes and content_hash == summary["content_set_sha256"], "screened_input_mismatch")
    return {"external_processing_approved": True, "review_reference": REFERENCE,
            "content_set_sha256": content_hash}


def prior_release_activity(stack, root, case_id):
    for release in root.parent.iterdir():
        if release == root or not re.fullmatch(r"[0-9a-f]{64}", release.name):
            continue
        cutover.require(release.is_dir() and not release.is_symlink(), "prior_release_path_invalid")
        stem = release / "runtime_state/workers/formal"
        for name in ("gpt_r1", "seed_r1"):
            lock = stem / f"{case_id}-{name}.lock"
            if lock.exists() or lock.is_symlink():
                cutover.acquire(stack, lock)
            run = release / "cases" / case_id / "runs" / name
            cutover.require(not run.is_symlink() and not run.exists(), "prior_fresh8_run_present")


def inspect_cases(root, previous, evidence, legacy, since, heartbeat):
    actions = {item["case"]: item["action"] for item in heartbeat["cases"]}
    cutover.require(heartbeat["batch_id"] == "dec6_formal_once", "unexpected_old_scheduler")
    rows, conflicts = {}, {}
    for case_id in cutover.CASE_IDS:
        try:
            with ExitStack() as case_locks:
                cutover.require(actions.get(case_id) == "case_stopped", "native_case_stop_unobserved")
                prior_release_activity(case_locks, root, case_id)
                handoff = cutover.check_case(case_locks, case_id, evidence["cases"][case_id],
                                             legacy["cases"][case_id], prior_verification_ns=since)
                cutover.require(handoff == previous["cases"][case_id], "previous_case_handoff_mismatch")
                rows[case_id] = handoff
        except BlockingIOError:
            conflicts[case_id] = "case_writer_lock_held"
        except (OSError, ValueError, KeyError, TypeError) as error:
            reason = str(error)
            conflicts[case_id] = reason if re.fullmatch(r"[a-z][a-z_0-9]+", reason) else "case_evidence_unavailable"
    return rows, conflicts


def update_history(path, data):
    if path.exists() or path.is_symlink():
        cutover.require(not path.is_symlink() and path.stat().st_uid == os.getuid()
                        and stat.S_IMODE(path.stat().st_mode) == 0o600, "unsafe_prior_clearance")
        if cutover.regular_bytes(path) == data:
            return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def prepare():
    freeze = verify()
    version = freeze["version"]
    cutover.require(ROOT == cutover.NEW / "releases" / version and version != PREVIOUS
                    and json.loads(cutover.regular_bytes(ROOT / "config.json"))["batch_id"] == EXPERIMENT,
                    "wrong_experiment_or_release")
    runtime = ROOT / "runtime_state"
    runtime.mkdir(mode=0o700, exist_ok=True)
    cutover.require(runtime.resolve(strict=True) == runtime and runtime.stat().st_uid == os.getuid()
                    and stat.S_IMODE(runtime.stat().st_mode) == 0o700, "unsafe_runtime_directory")
    prior = ROOT.parent / PREVIOUS / "runtime_state"
    prior_history = prior / "history_clearance.json"
    previous_raw = cutover.regular_bytes(prior_history)
    previous = json.loads(previous_raw)
    ownership_raw = cutover.pin(prior / "ownership.json", cutover.OWNERSHIP_SHA)
    legacy_raw = cutover.pin(prior / "legacy-review.json", cutover.LEGACY_SHA)
    ownership, legacy = json.loads(ownership_raw), json.loads(legacy_raw)
    cutover.require(prior_history.stat().st_uid == os.getuid()
                    and stat.S_IMODE(prior_history.stat().st_mode) == 0o600
                    and previous["freeze_version"] == PREVIOUS and previous["evidence_sha256"] == cutover.OWNERSHIP_SHA
                    and previous["legacy_sha256"] == cutover.LEGACY_SHA and set(previous["cases"]) == set(cutover.CASE_IDS)
                    and ownership["host"]["hostname"] == socket.gethostname()
                    and ownership["old_root"] == str(cutover.OLD) and ownership["scope"]["new_root"] == str(cutover.NEW),
                    "previous_handoff_identity_mismatch")
    evidence_files = ["screening/manifest.json", "audit/offline-risk-screen.json",
                      "audit/framework-screening-candidate.json"]
    screening, public, scanned = (json.loads(cutover.regular_bytes(ROOT / name))["cases"] for name in evidence_files)
    approved, content_conflicts = {}, {}
    for case_id in cutover.CASE_IDS:
        try:
            approved[case_id] = screening_decision(case_id, freeze["files"], screening[case_id],
                                                    public[case_id], scanned[case_id])
        except (ValueError, KeyError, TypeError) as error:
            content_conflicts[case_id] = str(error)
    content = {"experiment_id": EXPERIMENT, "freeze_version": version, "cases": approved,
               "evidence_digests": {name: freeze["files"][name] for name in evidence_files},
               "providers": ["packy", "ark"], "protocol": "court-formal-once-dec6-v1"}
    cutover.publish(runtime / "content_clearance.json", encoded(content))
    cutover.publish(runtime / "ownership.json", ownership_raw)
    cutover.publish(runtime / "legacy-review.json", legacy_raw)
    with ExitStack() as stack:
        cutover.acquire(stack, cutover.OLD / "state/locks/tick.lock")
        heartbeat = json.loads(cutover.regular_bytes(cutover.OLD / "state/heartbeat.json"))
        rows, conflicts = inspect_cases(ROOT, previous, ownership, legacy, prior_history.stat().st_mtime_ns, heartbeat)
        history = {"experiment_id": EXPERIMENT, "freeze_version": version, "evidence_sha256": cutover.OWNERSHIP_SHA,
                   "legacy_sha256": cutover.LEGACY_SHA, "prior_freeze_version": PREVIOUS,
                   "prior_clearance_sha256": hashlib.sha256(previous_raw).hexdigest(),
                   "archived_timeout_usage": "unknown", "cases": rows, "conflicts": conflicts}
        update_history(runtime / "history_clearance.json", encoded(history))
    return {"experiment_id": EXPERIMENT, "freeze_version": version, "handoff_content_ready": sorted(rows.keys() & approved.keys()),
            "ownership_conflicts": conflicts, "content_conflicts": content_conflicts, "quarantined": ["043"]}


if __name__ == "__main__":
    print(json.dumps(prepare(), sort_keys=True))
