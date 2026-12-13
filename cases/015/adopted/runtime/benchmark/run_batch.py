#!/usr/bin/env python3
"""Independent parallel runner for the frozen CourtFresh7 formal protocol."""
from __future__ import annotations

import argparse
import hashlib
import zipfile
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from aggregate import build as build_aggregate
from deliver import package_case
from engine.portable_lock import fcntl, process_alive
from freeze import ROOT, verify
from continuation import run_fingerprint, delivery_version
from risk_gate import DispatchBlocked, atomic, exclusion

CASE_IDS = ('015', '016', '017', '018', '019', '020', '038', '041', '042', '069', '070', '071')
RUNS = ("gpt_r1", "seed_r1")
FORMAL_FINISHED = {"completed", "agent_failure"}
RISK_TERMINAL = {"skipped_risk", "provider_blocked"}
FAILURE_TERMINAL = {"environment_failure", "grading_failure"}
TERMINAL = FORMAL_FINISHED | RISK_TERMINAL | FAILURE_TERMINAL
STATE = ROOT / "runtime_state" / "batch.json"
LOCK = ROOT / "runtime_state" / "batch.lock"
PROGRESS = Path(os.environ.get("COURT_PROGRESS_PATH", ROOT.parent / "progress.json"))
POLL_SECONDS = 2


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def read_state() -> dict:
    return read_json(STATE)


def lock_held(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    return False


def process_identity(pid):
    try:
        return Path("/proc", str(pid), "stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def owned_process(record):
    pid = record.get("pid")
    if type(pid) is not int or pid <= 0 or not process_alive(pid):
        return False
    token = record.get("process_identity")
    return token is None or process_identity(pid) == token


def run_path(case_id, run_name, mock):
    return ROOT / "cases" / case_id / ("offline_tests" if mock else "runs") / run_name


def worker_paths(case_id, run_name, mock):
    folder = ROOT / "runtime_state" / "workers" / ("mock" if mock else "formal")
    name = case_id + "-" + run_name
    return folder / (name + ".json"), folder / (name + ".lock"), folder / (name + ".log")


def unknown_dispatch(run):
    if any(run.rglob("unknown_dispatch.json")):
        return True
    for pending_path in run.rglob("inflight_request.json"):
        pending = read_json(pending_path)
        receipt = pending_path.parent / "call_cache" / (str(pending.get("request_hash", "")) + ".json")
        saved = read_json(receipt)
        if saved.get("request_hash") != pending.get("request_hash") or saved.get("record", {}).get("ok") is not True:
            from engine.llm import recorded_read_timeout
            if recorded_read_timeout(pending_path.parent, pending) is not None:
                continue
            atomic(pending_path.parent / "unknown_dispatch.json", {
                **pending, "error_code": "unknown_dispatch_requires_reconciliation",
                "usage_unknown": True, "detected_epoch": time.time(),
            })
            return True
    return False


def reconcile_inactive_dispatch(case_id, run_name, mock):
    # The worker may start after the snapshot. Hold its actual scene lock while
    # inspecting an apparently abandoned request; never classify a live call.
    run = run_path(case_id, run_name, mock)
    lock = worker_paths(case_id, run_name, mock)[1]
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return any(run.rglob("unknown_dispatch.json"))
        return unknown_dispatch(run)


def receipt_count(run):
    accepted = set()
    for path in run.rglob("call_cache/*.json"):
        saved = read_json(path)
        record = saved.get("record", {})
        response = saved.get("response", {})
        usage = response.get("usage", {})
        request_hash = saved.get("request_hash")
        if (isinstance(request_hash, str) and request_hash == path.stem and record.get("request_hash") == request_hash
                and record.get("ok") is True and isinstance(response.get("raw_id"), str) and response["raw_id"]
                and isinstance(response.get("text"), str) and response["text"].strip()
                and all(type(usage.get(name)) is int and usage[name] >= 0
                        for name in ("input_tokens", "output_tokens", "total_tokens"))
                and response.get("model_identity", {}).get("match") in {"exact", "known_provider_alias"}):
            accepted.add((str(path.parent), request_hash))
        else:
            raise RuntimeError("accepted_receipt_invalid")
    return len(accepted)


def task_snapshot(case_id, run_name, mock):
    run = run_path(case_id, run_name, mock)
    worker_path, worker_lock, log = worker_paths(case_id, run_name, mock)
    worker = read_json(worker_path)
    progress = read_json(run / "progress.json")
    active = lock_held(worker_lock) and owned_process(worker)
    formal = read_json(run / "formal_scores" / ("mock-summary.json" if mock else "summary.json"))
    graders = formal.get("graders", {})
    scores = 0 if mock else sum(row.get("status") == "completed" for row in graders.values() if isinstance(row, dict))
    started = bool(worker or progress or formal or any(run.rglob("call_cache/*.json")))
    dispatch_evidence = any(run.rglob("call_cache/*.json")) or any(run.rglob("inflight_request.json"))
    for attempts in run.rglob("call_attempts.jsonl"):
        dispatch_evidence = dispatch_evidence or any(json.loads(line).get("dispatch_attempted") is True
            for line in attempts.read_text(encoding="utf-8").splitlines() if line.strip())
    return {"pid": worker.get("pid") if active else None, "active": active,
            "phase": worker.get("phase"), "heartbeat_epoch": worker.get("heartbeat_epoch"),
            "stage": progress.get("stage"), "step": progress.get("completed_steps"),
            "receipts": None if mock or not started else receipt_count(run), "scores": None if mock or not started else scores,
            "execution_status": "started" if dispatch_evidence else "not_started",
            "log": str(log)}


def initial_state(mock: bool, selected: tuple) -> dict:
    frozen = verify()
    screening = read_json(ROOT / "screening" / "manifest.json")
    config = read_json(ROOT / "config.json")
    cases = {}
    for case_id in CASE_IDS:
        screen = screening["cases"][case_id]
        blocked = exclusion(case_id)
        status = blocked["status"] if blocked else screen["status"] if screen["status"] != "approved" else "waiting" if case_id in selected else "locked"
        task_status = status if status in {"skipped_risk", "provider_blocked"} else "waiting"
        cases[case_id] = {"status": status, "screening": screen["status"], "reason": blocked["reason"] if blocked else screen.get("reason"),
            "provider_scope": blocked.get("provenance", {}).get("restriction_scope", blocked.get("scope", blocked.get("provider_scope", blocked.get("provider")))) if blocked else None,
            "tasks": {name: {"status": task_status, "model": config["lawyer_profiles"][name.split("_")[0]]["model"],
                             "effort": config["lawyer_profiles"][name.split("_")[0]]["effort"]} for name in RUNS},
            "step": None, "receipts": None, "scores": None, "zip_verified": False,
            "execution_status": "not_started", "scheduling_terminal": status in TERMINAL,
            "formal_evaluation_completed": False, "score": None,
            "exclude_from_aggregate": status in RISK_TERMINAL | FAILURE_TERMINAL}
    return {"schema": "court-fresh7-batch-v2", "freeze_version": frozen["version"], "mock": mock,
            "created_epoch": time.time(), "updated_epoch": time.time(), "selected_cases": list(selected),
            "manager_pid": os.getpid(), "manager_status": "running", "cases": cases}


def write_state(state: dict) -> None:
    state["updated_epoch"] = time.time()
    atomic(STATE, state)
    atomic(PROGRESS, {"updated_epoch": state["updated_epoch"], "cases": {
        case_id: {key: row.get(key) for key in ("status", "step", "receipts", "scores", "zip_verified")}
        for case_id, row in state["cases"].items()}})


def task_counts(case_id: str, mock: bool) -> tuple:
    snapshots = [task_snapshot(case_id, name, mock) for name in RUNS]
    def total(field):
        values = [row[field] for row in snapshots if row.get(field) is not None]
        return sum(values) if values else None
    return total("step"), total("receipts"), total("scores")


def require_ready(case_id, mock, freeze_version):
    blocked = exclusion(case_id)
    if blocked:
        raise DispatchBlocked(blocked["status"], blocked["reason"])
    if not mock:
        from launch_gate import require_case_ready
        require_case_ready(case_id, freeze_version)


def run_task(case_id: str, run_name: str, mock: bool, freeze_version: str, phase=None) -> dict:
    os.environ["COURT_CASE_ID"] = case_id
    os.environ["COURT_RUNTIME_STATE"] = str(ROOT / "runtime_state")
    if verify()["version"] != freeze_version:
        raise RuntimeError("frozen_source_hash_changed")
    require_ready(case_id, mock, freeze_version)
    from engine.registry import resolve_case
    from engine.run import run_one
    from scoring.formal import grade_formal
    case = resolve_case(case_id)
    run = run_path(case_id, run_name, mock)
    if unknown_dispatch(run):
        raise RuntimeError("unknown_dispatch_requires_reconciliation")
    if phase:
        phase("court")
    if mock:
        summary = run_one(case, run, profile="reference" if run_name == "gpt_r1" else "weak",
                          mock=True, seed=8, fingerprint=freeze_version)
    else:
        profile = read_json(ROOT / "config.json")["lawyer_profiles"][run_name.split("_")[0]]
        summary = run_one(case, run, candidate=profile["provider"], mock=False, seed=8,
                          fingerprint=run_fingerprint(run, freeze_version), effort=profile["effort"])
    if phase:
        phase("grading")
    grade = grade_formal(case, run, mock=mock, **({} if mock else {"score_mode": "combined_rubric"}))
    if not mock and grade.get("status") != "completed":
        return {"status": "grading_failure", "court_status": summary["status"],
                "grading_status": grade.get("status"), "reason": "formal_grading_incomplete"}
    return {"status": summary["status"], "court_status": summary["status"], "grading_status": grade["status"]}


def classify_failure(error: BaseException) -> tuple:
    status = getattr(error, "status", None)
    if status in {"skipped_risk", "provider_blocked", "blocked_history", "blocked_dependency"}:
        return status, getattr(error, "reason", type(error).__name__)
    code = str(getattr(error, "code", str(error).partition(":")[0]))
    if code == "provider_blocked":
        return "provider_blocked", "provider_safety_refusal"
    if code in {"unknown_dispatch", "unknown_dispatch_requires_reconciliation"}:
        return "environment_failure", "unknown_dispatch_requires_reconciliation"
    return "environment_failure", str(getattr(error, "code", type(error).__name__))


def worker_main(case_id, run_name, mock):
    frozen = verify()["version"]
    path, lock_path, log = worker_paths(case_id, run_name, mock)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        previous = read_json(path)
        if previous.get("freeze_version") == frozen and previous.get("status") in TERMINAL:
            return 0
        worker = {"case_id": case_id, "run_name": run_name, "mock": mock, "freeze_version": frozen,
                  "pid": os.getpid(), "process_identity": process_identity(os.getpid()), "status": "running",
                  "phase": "starting", "started_epoch": time.time(), "log": str(log)}
        stopped = threading.Event()
        guard = threading.Lock()
        def save_phase(phase):
            with guard:
                worker.update(phase=phase, heartbeat_epoch=time.time())
                atomic(path, worker)
        def heartbeat():
            while not stopped.wait(5):
                with guard:
                    worker["heartbeat_epoch"] = time.time()
                    atomic(path, worker)
        save_phase("starting")
        thread = threading.Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            result = run_task(case_id, run_name, mock, frozen, save_phase)
        except BaseException as error:
            status, reason = classify_failure(error)
            result = {"status": status, "reason": reason, "failure_phase": worker["phase"]}
            if worker["phase"] == "grading" and status == "environment_failure" and "unknown_dispatch" not in reason:
                result["status"] = "grading_failure"
        finally:
            stopped.set()
            thread.join(timeout=2)
        worker.update(result)
        worker.update(ended_epoch=time.time(), heartbeat_epoch=time.time(), phase="finished")
        atomic(path, worker)
    return 0


def refresh_case(state, case_id, mock):
    row = state["cases"][case_id]
    for run_name, task in row["tasks"].items():
        worker = read_json(worker_paths(case_id, run_name, mock)[0])
        if (task.get("reason") != "unknown_dispatch_requires_reconciliation"
                and worker.get("freeze_version") == state["freeze_version"] and worker.get("status") in TERMINAL
                and not lock_held(worker_paths(case_id, run_name, mock)[1])):
            task.update({key: worker[key] for key in ("status", "reason", "failure_phase", "court_status", "grading_status") if key in worker})
        task.update(task_snapshot(case_id, run_name, mock))
    row["step"], row["receipts"], row["scores"] = task_counts(case_id, mock)
    row["active_processes"] = sum(task.get("active", False) for task in row["tasks"].values())
    statuses = [task["status"] for task in row["tasks"].values()]
    blocked = exclusion(case_id)
    if blocked or any(status in {"skipped_risk", "provider_blocked"} for status in statuses):
        row["status"] = blocked["status"] if blocked else next(status for status in statuses if status in {"skipped_risk", "provider_blocked"})
        source = blocked or next(task for task in row["tasks"].values() if task["status"] in RISK_TERMINAL)
        row["reason"] = source.get("reason")
        row["provider_scope"] = source.get("provenance", {}).get("restriction_scope", source.get("scope", source.get("provider_scope", source.get("provider"))))
        if blocked:
            for task in row["tasks"].values():
                if not task.get("active") and task["status"] not in FORMAL_FINISHED:
                    task.update(status=blocked["status"], reason=blocked["reason"], provider_scope=row["provider_scope"])
        row.update(score=None, exclude_from_aggregate=True)
    elif all(status in {"completed", "agent_failure"} for status in statuses):
        row["status"] = "agent_failure" if "agent_failure" in statuses else "completed"
    elif row["active_processes"]:
        row["status"] = "running"
    elif "retry_wait" in statuses:
        row["status"] = "retry_wait"
    elif "queued" in statuses:
        row["status"] = "queued"
    elif any(status in FAILURE_TERMINAL for status in statuses):
        row["status"] = next(status for status in statuses if status in FAILURE_TERMINAL)
        source = next(task for task in row["tasks"].values() if task["status"] == row["status"])
        row.update(reason=source.get("reason"), score=None, exclude_from_aggregate=True)
    else:
        row["status"] = next((status for status in statuses if status != "waiting"), "waiting")
        failure = next((task for task in row["tasks"].values() if task["status"] == row["status"] and task.get("reason")), None)
        if failure:
            row["reason"] = failure["reason"]
    row["execution_status"] = "not_started" if all(task.get("execution_status") == "not_started" for task in row["tasks"].values()) else "started"
    row["scheduling_terminal"] = (row["status"] in RISK_TERMINAL or all(task["status"] in TERMINAL for task in row["tasks"].values())) and not row["active_processes"]
    row["formal_evaluation_completed"] = not mock and row["status"] in FORMAL_FINISHED and row.get("scores") == 4 and row.get("zip_verified") is True
    if row.get("evidence_validation_failed"):
        row.update(status=row.get("evidence_failure_status", "environment_failure"), reason="local_evidence_validation_failed",
                   scheduling_terminal=True, formal_evaluation_completed=False, exclude_from_aggregate=True, score=None)
    update_conclusion(row)


def update_conclusion(row):
    row["terminal_conclusion"] = {key: row.get(key) for key in ("status", "reason", "provider_scope", "execution_status", "formal_evaluation_completed", "score", "exclude_from_aggregate")}


def delivery_valid(state, case_id):
    from deliver import verify_archive
    row = state["cases"][case_id]
    area = "exclusion_results" if not state.get("mock") and row["status"] in RISK_TERMINAL else "formal_results"
    version = delivery_version(case_id, state["freeze_version"]) if not state.get("mock") else state["freeze_version"]
    path = ROOT / area / version / case_id / "delivery.json"
    record = read_json(path)
    if not record or record.get("freeze_version") != version:
        return False
    archive = Path(record.get("archive", ""))
    try:
        manifest = verify_archive(archive)
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        return (digest == record.get("archive_sha256") and manifest.get("freeze_version") == version
                and manifest.get("case_id") == case_id and manifest.get("delivery_kind") == record.get("delivery_kind")
                and (area != "exclusion_results" or manifest.get("delivery_kind") == "exclusion_audit"))
    except (OSError, ValueError, RuntimeError, KeyError, zipfile.BadZipFile):
        return False


def finalize_case(state, case_id, mock):
    row = state["cases"][case_id]
    if row["status"] not in TERMINAL or row.get("active_processes"):
        return
    if row.get("zip_verified") and delivery_valid(state, case_id):
        update_conclusion(row)
        return
    try:
        if not mock and row["status"] in {"completed", "agent_failure"}:
            from scoring.formal import build_four_scores
            build_four_scores(ROOT / "cases" / case_id, mode="combined_rubric")
        delivery = package_case(case_id, mock, conclusion=row)
        row["zip_verified"] = delivery["zip_verified"]
        row["delivery_kind"] = delivery.get("delivery_kind")
        row["formal_evaluation_completed"] = bool(delivery.get("formal_evaluation_completed", False))
        row["score"] = delivery.get("score")
        row["exclude_from_aggregate"] = delivery.get("exclude_from_aggregate", True)
        row["delivery_conclusion_sha256"] = hashlib.sha256(json.dumps(row.get("terminal_conclusion", {}), sort_keys=True).encode()).hexdigest()
        row.pop("finalization_error", None)
    except Exception as error:
        row["finalization_error"] = type(error).__name__
        row["zip_verified"] = False
        from diagnostics import observe
        observe(case_id=case_id, run_name=None, failure_type="grading_failure", phase="delivery",
                error=error, source_path=ROOT / "formal_results" / state["freeze_version"] / case_id,
                freeze_version=state["freeze_version"], recoverability="safe_local_finalize")
        if row["status"] not in {"skipped_risk", "provider_blocked"}:
            row["status"] = "grading_failure"
    update_conclusion(row)


def inspect_case(state, case_id, mock, allow_finalize=True, allow_reconcile=True):
    """Check persisted evidence and record only redacted local diagnostics."""
    from diagnostics import observe
    row = state["cases"][case_id]
    phase = "court_evidence"
    source_path = ROOT / "cases" / case_id
    try:
        refresh_case(state, case_id, mock)
        for run_name, task in row["tasks"].items():
            run = run_path(case_id, run_name, mock)
            source_path = run
            progress = read_json(run / "progress.json")
            if progress and (not isinstance(progress.get("stage"), str) or
                    (progress.get("completed_steps") is not None and (type(progress["completed_steps"]) is not int or progress["completed_steps"] < 0))):
                raise RuntimeError("invalid_court_progress_metadata")
            pending_unknown = reconcile_inactive_dispatch(case_id, run_name, mock) if allow_reconcile and not task.get("active") else any(run.rglob("unknown_dispatch.json"))
            if not task.get("active") and task.get("status") not in RISK_TERMINAL and pending_unknown:
                task.update(status="environment_failure", reason="unknown_dispatch_requires_reconciliation")
            if task.get("status") in FAILURE_TERMINAL:
                reason = task.get("reason", task["status"])
                observe(case_id=case_id, run_name=run_name, failure_type=task["status"],
                        phase=task.get("failure_phase", task.get("phase") or "unknown"), error=RuntimeError(reason),
                        source_path=run, freeze_version=state["freeze_version"],
                        recoverability="unknown_dispatch_requires_reconciliation" if "unknown_dispatch" in reason else "no_automatic_retry")
            formal = run / "formal_scores" / "summary.json"
            if not mock and read_json(formal).get("status") == "completed":
                phase = "grading_evidence"
                source_path = formal
                from scoring.formal import _verify_proof
                grades = sorted((run / "formal_scores").glob("grader_*.json"))
                if {path.name for path in grades} != {"grader_gpt.json", "grader_seed.json"}:
                    raise RuntimeError("grading_receipts_missing")
                for grading in grades:
                    grade = read_json(grading)
                    if grade.get("status") != "completed" or not grade.get("receipts"):
                        raise RuntimeError("grading_receipts_missing")
                    for proof in grade["receipts"]:
                        _verify_proof(run, proof)
                phase = "court_evidence"
        refresh_case(state, case_id, mock)
        if not mock and row["status"] in FORMAL_FINISHED:
            phase = "grading_evidence"
            from deliver import verify_formal_case
            case = ROOT / "cases" / case_id
            if (case / "formal_scores" / "four-scores.json").is_file():
                verify_formal_case(case, state["freeze_version"])
            phase = "court_evidence"
        if allow_finalize:
            finalize_case(state, case_id, mock)
    except Exception as error:
        failure_type = "grading_failure" if phase == "grading_evidence" else "environment_failure"
        if row.get("status") not in RISK_TERMINAL:
            row.update(status=failure_type, reason="local_evidence_validation_failed",
                       scheduling_terminal=True, formal_evaluation_completed=False, exclude_from_aggregate=True, score=None,
                       evidence_validation_failed=True, evidence_failure_status=failure_type)
        observe(case_id=case_id, run_name=None, failure_type=failure_type, phase=phase,
                error=error, source_path=source_path, freeze_version=state["freeze_version"],
                recoverability="no_automatic_retry")
        update_conclusion(row)
    return row


def start_worker(case_id, run_name, mock):
    path, worker_lock, log = worker_paths(case_id, run_name, mock)
    log.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-E", "-s", "-S", "-B", "-X", "utf8", "-u",
               str(ROOT / "run_batch.py"), "--worker", case_id, run_name]
    if mock:
        command.append("--mock")
    with log.open("a", encoding="utf-8") as stream:
        return subprocess.Popen(command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                                stdout=stream, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)


def run_foreground(mock: bool, selected: tuple, max_parallel: int, resume: bool) -> int:
    frozen = verify()
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a+") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("batch_manager_already_running")
        existing = read_state()
        if existing and not resume:
            raise RuntimeError("batch_already_exists_use_resume_preserve_history")
        state = existing or initial_state(mock, selected)
        if state.get("freeze_version") != frozen["version"] or state.get("mock") != mock:
            raise RuntimeError("resume_batch_identity_mismatch")
        state.update(manager_pid=os.getpid(), manager_status="running", max_parallel=max_parallel,
                     manager_process_identity=process_identity(os.getpid()), selected_cases=list(selected))
        children = {}
        while True:
            active = 0
            jobs = []
            for run_name in RUNS:
                for case_id in selected:
                    task = state["cases"][case_id]["tasks"][run_name]
                    if state["cases"][case_id].get("evidence_validation_failed"):
                        continue
                    path, worker_lock, log = worker_paths(case_id, run_name, mock)
                    worker = read_json(path)
                    child = children.get((case_id, run_name))
                    child_alive = child is not None and child.poll() is None
                    held = lock_held(worker_lock)
                    if held or child_alive:
                        active += 1
                        task["status"] = "running" if held and owned_process(worker) else "starting"
                        continue
                    if worker.get("freeze_version") == frozen["version"] and worker.get("status") not in {None, "running"}:
                        task.update({key: value for key, value in worker.items() if key in {"status", "reason", "court_status", "grading_status", "ended_epoch", "failure_phase"}})
                    if task["status"] in TERMINAL:
                        continue
                    if unknown_dispatch(run_path(case_id, run_name, mock)):
                        task.update(status="environment_failure", reason="unknown_dispatch_requires_reconciliation")
                        continue
                    if task["status"] in {"running", "starting"}:
                        recoveries = task.get("recoveries", 0) + 1
                        task.update(recoveries=recoveries, status="retry_wait", reason="worker_process_interrupted",
                                    next_retry_epoch=time.time() + min(60, 2 ** min(recoveries, 6)))
                    if task["status"] in {"environment_failure", "grading_failure"}:
                        continue
                    try:
                        require_ready(case_id, mock, frozen["version"])
                    except Exception as error:
                        task["status"], task["reason"] = classify_failure(error)
                        continue
                    if task.get("next_retry_epoch", 0) > time.time():
                        continue
                    task["status"] = "queued"
                    jobs.append((case_id, run_name))
            for case_id, run_name in jobs[:max(0, max_parallel - active)]:
                task = state["cases"][case_id]["tasks"][run_name]
                path, worker_lock, log = worker_paths(case_id, run_name, mock)
                children[(case_id, run_name)] = start_worker(case_id, run_name, mock)
                task.update(status="starting", submitted_epoch=time.time())
                active += 1
            for case_id in selected:
                inspect_case(state, case_id, mock)
            state["active_processes"] = sum(row.get("active_processes", 0) for row in state["cases"].values())
            state["manager_heartbeat_epoch"] = time.time()
            write_state(state)
            if not active and not jobs:
                break
            time.sleep(POLL_SECONDS)
        state["manager_status"] = "terminal" if all(state["cases"][case_id].get("scheduling_terminal") for case_id in selected) else "waiting"
        state["formal_evaluation_completed"] = all(state["cases"][case_id].get("formal_evaluation_completed") for case_id in selected)
        write_state(state)
        build_aggregate(state)
    return 0


def background(mock: bool, selected: tuple, max_parallel: int, resume: bool) -> dict:
    if lock_held(LOCK):
        return {"already_running": True, "pid": read_state().get("manager_pid")}
    command = [sys.executable, "-u", str(ROOT / "run_batch.py"), "--foreground",
               "--max-parallel", str(max_parallel), "--cases", ",".join(selected)]
    if not resume:
        command.append("--new")
    if mock:
        command.append("--mock")
    log = ROOT / "runtime_state" / "manager.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as stream:
        process = subprocess.Popen(command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
    result = {"pid": process.pid, "started_epoch": time.time(), "log": str(log)}
    atomic(ROOT / "runtime_state" / "manager.pid", result)
    return result


def status() -> None:
    value = read_state()
    if value:
        for case_id in value["cases"]:
            refresh_case(value, case_id, value["mock"])
        value["manager_alive"] = lock_held(LOCK)
        value["active_processes"] = sum(row.get("active_processes", 0) for row in value["cases"].values())
    print(json.dumps(value if value else {"status": "not_started"}, ensure_ascii=False, indent=2))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--start", action="store_true")
    mode.add_argument("--resume", action="store_true")
    mode.add_argument("--status", action="store_true")
    mode.add_argument("--foreground", action="store_true")
    mode.add_argument("--worker", nargs=2, metavar=("CASE", "RUN"))
    parser.add_argument("--new", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--cases", default=",".join(CASE_IDS))
    parser.add_argument("--max-parallel", type=int, default=4)
    arguments = parser.parse_args()
    selected = tuple(dict.fromkeys(part for part in arguments.cases.split(",") if part))
    if not selected or any(case_id not in CASE_IDS for case_id in selected):
        parser.error("--cases contains an unsupported case")
    if not 1 <= arguments.max_parallel <= 8:
        parser.error("--max-parallel must be between 1 and 8")
    if arguments.status:
        status()
        return 0
    if arguments.worker:
        case_id, run_name = arguments.worker
        if case_id not in CASE_IDS or run_name not in RUNS:
            parser.error("invalid worker case or run")
        return worker_main(case_id, run_name, arguments.mock)
    if arguments.foreground:
        return run_foreground(arguments.mock, selected, arguments.max_parallel, not arguments.new)
    print(json.dumps(background(arguments.mock, selected, arguments.max_parallel, arguments.resume)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
