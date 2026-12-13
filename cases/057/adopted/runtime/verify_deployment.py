"""Verify a deployed formal batch; --supervisor also checks two live 60-second cycles."""
import argparse
from collections import deque
import json
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
case_ids = ("043", "050", "051", "052", "054", "056", "057", "058")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check(condition, code):
    if not condition:
        raise ValueError(code)


def verify_release(root, supervisor):
    sys.path.insert(0, str(root))
    from deliver import verify_delivery
    from freeze import verify
    source = verify()
    version = source["version"]
    runtime = root / "runtime_state"
    state = load(runtime / "batch.json")
    results = root / "formal_results" / version
    aggregate = load(results / "aggregate.json")
    check(all(record["freeze_version"] == version for record in (state, aggregate)), "version_mismatch")
    check(state.get("mock") is False and aggregate.get("mock") is False, "formal_mode_required")
    check(set(case_ids) == set(state["cases"]) == set(aggregate["cases"]), "case_set_mismatch")
    common = set(aggregate["common_valid_cases"])
    check(common == {case_id for case_id, row in aggregate["cases"].items() if row["score"] is not None}
          and len(common) / len(case_ids) == aggregate["effective_evaluation_coverage"], "coverage_mismatch")
    cases = {}
    for case_id in case_ids:
        row = state["cases"][case_id]
        stats = aggregate["cases"][case_id]
        receipt = verify_delivery(results / case_id / "delivery.json")
        outcome = receipt["outcome"]
        check(receipt["freeze_version"] == version and receipt["mode"] == "formal" and receipt["case_id"] == case_id,
              "delivery_identity_mismatch_" + case_id)
        check(outcome["status"] == stats["status"] == row["status"] and row["zip_verified"] is True,
              "outcome_mismatch_" + case_id)
        if receipt["artifact_kind"] in {"blocker", "failure"}:
            check(case_id not in common and stats["exclude_from_aggregate"] is True
                  and outcome["score"] is None and stats["score"] is None and row["score"] is None and outcome["reason"],
                  "invalid_excluded_case_" + case_id)
        cases[case_id] = {"status": row["status"], "reason": outcome["reason"], "artifact": receipt["artifact_kind"],
                          "receipts": row.get("receipts"), "scores": row.get("scores"), "verified": True}
    report = {"freeze_version": version, "source_files": len(source["files"]), "cases": cases,
              "common_valid_cases": sorted(common), "coverage": aggregate["effective_evaluation_coverage"],
              "verified_archives": len(cases), "verified_sidecars": len(cases),
              "reported_receipts": sum(row["receipts"] or 0 for row in cases.values()),
              "reported_scores": sum(row["scores"] or 0 for row in cases.values())}
    if supervisor:
        report["supervisor"] = verify_supervisor(root, runtime, version)
    return report


def verify_supervisor(root, runtime, version):
    heartbeat = load(runtime / "supervisor_heartbeat.json")
    check(heartbeat["freeze_version"] == version and heartbeat["freeze_verified"] is True, "heartbeat_version_mismatch")
    pid = heartbeat["pid"]
    check(type(pid) is int and pid > 0 and pid == load(runtime / "supervisor.pid")["pid"], "supervisor_pid_mismatch")
    proc = Path("/proc", str(pid))
    proc_token = (proc / "stat").read_text().rsplit(")", 1)[1].split()[19]
    check(proc_token == heartbeat["process_identity"], "supervisor_process_identity_mismatch")
    check((proc / "cwd").resolve(strict=True) == root, "supervisor_working_directory_mismatch")
    args = (proc / "cmdline").read_bytes().split(b"\x00")
    check(bytes(root / "supervisor.py") in args, "supervisor_command_mismatch")
    with (runtime / "supervisor_audit.jsonl").open(encoding="utf-8") as stream:
        recent = list(deque((json.loads(line) for line in stream if line.endswith("\n")), maxlen=3))
    check(all(row["pid"] == pid and row["process_identity"] == proc_token and row["freeze_version"] == version
              for row in recent), "supervisor_identity_changed")
    check(len(recent) == 3 and all(row["freeze_verified"] is True for row in recent), "supervisor_cycles_pending")
    spans = [b["checked_epoch"] - a["checked_epoch"] for a, b in zip(recent, recent[1:])]
    check(all(b["cycle"] == a["cycle"] + 1 for a, b in zip(recent, recent[1:])) and min(spans) >= 60,
          "supervisor_intervals_unverified")
    age = time.time() - recent[-1]["checked_epoch"]
    check(0 <= age < 125, "supervisor_heartbeat_stale")
    return {"pid": pid, "cycles": [row["cycle"] for row in recent], "interval_seconds": spans,
            "span_seconds": sum(spans), "age_seconds": age, "active_workers": recent[-1]["active_processes"],
            "recovery_enabled": b"--no-recovery" not in args, "cwd_verified": True, "process_identity_verified": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release_directory", type=Path, nargs="?", default=Path.cwd())
    parser.add_argument("--supervisor", action="store_true")
    arguments = parser.parse_args()
    print(json.dumps(verify_release(arguments.release_directory.resolve(strict=True), arguments.supervisor), sort_keys=True))
