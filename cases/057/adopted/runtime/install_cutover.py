"""Install seven native stop receipts into this release and preserve legacy history."""
import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import tempfile

from freeze import ROOT, verify


CASE_IDS = ("050", "051", "052", "054", "056", "057", "058")
OLD = Path("/srv/example-project/legal_benchmark/CourtBatchDec6")
NEW = OLD.parent / "CourtDec6Fresh8"
OWNERSHIP_SHA = "dcaeefb1e70cd17f4bbdca703341d4e82dbcd9a77d18c32204e60f4a1f12e89f"
LEGACY_SHA = "82d6a06e8a55e3c69f6cee1794b78877bf48f8640302879920814eed6511ddc2"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def regular_bytes(path):
    require(path.resolve(strict=True) == path.absolute() and stat.S_ISREG(path.stat().st_mode),
            "unexpected_file_or_symlink")
    return path.read_bytes()


def pin(path, expected):
    content = regular_bytes(path)
    require(hashlib.sha256(content).hexdigest() == expected, "source_evidence_changed")
    return content


def publish(path, content):
    if path.exists() or path.is_symlink():
        require(regular_bytes(path) == content and stat.S_IMODE(path.stat().st_mode) == 0o600
                and path.stat().st_uid == os.getuid(), "existing_installation_conflicts")
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".cutover-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def acquire(stack, path):
    require(path.resolve(strict=True) == path and stat.S_ISREG(path.stat().st_mode), "unsafe_lock_path")
    stream = stack.enter_context(path.open("rb"))
    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)


def check_case(stack, case_id, receipt, legacy, prior_verification_ns=None):
    case = OLD / "cases" / case_id / "project" / ("CA-PILOT-" + case_id)
    for kind in ("mac", "repair", "case"):
        acquire(stack, OLD / "state/locks" / (kind + "-" + case_id + ".lock"))
    acquire(stack, case / ".run.lock")
    marker = case / "STOP_REQUESTED.json"
    require(str(marker.relative_to(OLD)) == receipt["marker"], "marker_path_mismatch")
    stop = json.loads(pin(marker, receipt["marker_sha256"]))
    require(stop.get("case") == case_id and stop.get("source") == "operator_case_stop"
            and stop.get("purpose") == "handoff_to_CourtDec6Fresh8" and stop.get("batch_id") == "dec6_formal_once",
            "wrong_stop_owner")
    state = json.loads(regular_bytes(OLD / "state/cases" / (case_id + ".json")))
    require(state["case"] == case_id and state["batch_id"] == "dec6_formal_once"
            and state["status"] == "blocked_external" and state["worker_finished"] is True and not state["inflight"],
            "old_worker_not_settled")
    for kind in ("worker", "repair"):
        path = OLD / "state/processes" / (kind + "-" + case_id + ".json")
        if path.is_file():
            owner = json.loads(regular_bytes(path))
            process = Path("/proc") / str(int(owner["pid"])) / "stat"
            if process.is_file():
                fields = process.read_text().rsplit(")", 1)[1].split()
                current_boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
                require(fields[0] == "Z" or owner.get("boot_id") != current_boot
                        or int(fields[19]) != owner.get("start_ticks"), "old_process_still_active")
    require(not any(json.loads(regular_bytes(path)).get("status") == "applying"
                    for path in (OLD / "state/repairs" / case_id / "history").glob("*/record.json")),
            "old_repair_still_active")
    runs = case / "runs"
    require(not any(path for name in ("unknown_dispatch.json", "inflight_request.json")
                    for path in runs.rglob(name)), "old_inflight_marker")
    require(not (runs / "seed_r1").exists() and legacy["seed_run_directory_present"] is False,
            "prior_seed_session_present")
    require(json.loads(regular_bytes(runs / "gpt_r1/summary.json"))["status"] == "paused"
            and not (case / "formal_scores/four-scores.json").exists()
            and not (OLD / "delivery" / ("CA-PILOT-" + case_id + "-FormalOnce-English.zip")).exists(),
            "old_completion_or_delivery")
    ledger = runs / "gpt_r1/call_attempts.jsonl"
    require(str(ledger.relative_to(OLD)) == legacy["ledger_path"], "old_ledger_path_mismatch")
    require(ledger.resolve(strict=True) == ledger and ledger.is_file(), "old_ledger_path_mismatch")
    info = ledger.stat()
    if prior_verification_ns is None or max(info.st_ctime_ns, info.st_mtime_ns) >= prior_verification_ns:
        pin(ledger, legacy["ledger_sha256"])
    return {"old_run_stopped": True, "old_restart_disabled": True, "active_processes": False,
            "valid_lock": False, "inflight_request": False, "completed": False,
            "current_ownership_verified": True, "stop_marker": str(marker),
            "stop_marker_sha256": receipt["marker_sha256"],
            "prior_gpt_request_unreconciled": bool(legacy["same_logical_request_prior_timeout_lines"])}


def install(ownership_path, legacy_path):
    version = verify()["version"]
    require(ROOT == NEW / "releases" / version, "wrong_release_location")
    ownership_raw = pin(ownership_path, OWNERSHIP_SHA)
    ownership = json.loads(ownership_raw)
    legacy_raw = pin(legacy_path, LEGACY_SHA)
    legacy = json.loads(legacy_raw)
    require(ownership["host"]["hostname"] == socket.gethostname()
            and ownership["host"]["ssh_endpoint"] == "ssh.invalid:22"
            and ownership["old_root"] == legacy["source_root"] == str(OLD)
            and ownership["scope"]["new_root"] == str(NEW) and legacy["source_batch"] == "dec6_formal_once"
            and set(ownership["cases"]) == set(legacy["cases"]) == set(CASE_IDS), "wrong_handoff_scope")
    runtime = ROOT / "runtime_state"
    runtime.mkdir(mode=0o700, exist_ok=True)
    require(runtime.resolve() == runtime and runtime.is_dir() and runtime.stat().st_uid == os.getuid()
            and not runtime.stat().st_mode & 0o022, "unsafe_runtime_directory")
    with ExitStack() as stack:
        acquire(stack, OLD / "state/locks/tick.lock")
        heartbeat = json.loads(regular_bytes(OLD / "state/heartbeat.json"))
        actions = {item["case"]: item["action"] for item in heartbeat["cases"]}
        require(heartbeat["batch_id"] == "dec6_formal_once" and all(actions.get(cid) == "case_stopped" for cid in CASE_IDS),
                "native_case_stop_unobserved")
        cases = {cid: check_case(stack, cid, ownership["cases"][cid], legacy["cases"][cid]) for cid in CASE_IDS}
        clearance = {"freeze_version": version, "evidence_sha256": OWNERSHIP_SHA, "legacy_sha256": LEGACY_SHA,
                     "cases": cases}
        publish(runtime / "ownership.json", ownership_raw)
        publish(runtime / "legacy-review.json", legacy_raw)
        publish(runtime / "history_clearance.json", (json.dumps(clearance, sort_keys=True, indent=2) + "\n").encode())
    return {"version": version, "transferred": list(cases),
            "gpt_terminal_slot_needs_reconciliation": [cid for cid, row in cases.items() if row["prior_gpt_request_unreconciled"]]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ownership_json", type=Path)
    parser.add_argument("legacy_json", type=Path)
    args = parser.parse_args()
    print(json.dumps(install(args.ownership_json, args.legacy_json), sort_keys=True))
