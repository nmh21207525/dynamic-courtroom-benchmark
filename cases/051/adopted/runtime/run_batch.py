#!/usr/bin/env python3
"""Independent parallel runner for the frozen CourtDec6Fresh8 protocol."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from aggregate import build as build_aggregate
from deliver import package_case
from engine.portable_lock import fcntl, process_alive
from freeze import ROOT, verify
from risk_gate import DispatchBlocked, atomic, exclusion

CASE_IDS = ("043", "050", "051", "052", "054", "056", "057", "058")
RUNS = ("gpt_r1", "seed_r1")
SCORED = {"completed", "agent_failure"}
EXCLUDED = {"skipped_risk", "provider_blocked"}
PREREQUISITES = {"blocked_history", "blocked_dependency"}
TERMINAL = SCORED | EXCLUDED | PREREQUISITES | {
    "environment_failure", "grading_failure", "reconciliation_required", "delivery_failure"}
STATE = ROOT / "runtime_state" / "batch.json"
LOCK = ROOT / "runtime_state" / "batch.lock"
PROGRESS = Path(os.environ.get("COURT_PROGRESS_PATH", ROOT / "runtime_state" / "progress.json"))
POLL_SECONDS = 2


def read_json(path):
    value = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    if not isinstance(value, dict):
        raise ValueError("invalid_state_record")
    return value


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
            atomic(pending_path.parent / "unknown_dispatch.json", {
                **pending, "error_code": "unknown_dispatch_requires_reconciliation",
                "usage_unknown": True, "detected_epoch": time.time(),
            })
            return True
    return False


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
    return len(accepted)


def task_snapshot(case_id, run_name, mock):
    run = run_path(case_id, run_name, mock)
    worker_path, worker_lock, log = worker_paths(case_id, run_name, mock)
    worker = read_json(worker_path)
    progress = read_json(run / "progress.json")
    active = lock_held(worker_lock)
    formal = read_json(run / "formal_scores" / ("mock-summary.json" if mock else "summary.json"))
    graders = formal.get("graders", {})
    scores = 0 if mock else sum(row.get("status") == "completed" for row in graders.values() if isinstance(row, dict))
    started = bool(worker or progress or formal or any(run.rglob("call_cache/*.json")))
    return {"pid": worker.get("pid") if active and owned_process(worker) else None, "active": active,
            "phase": worker.get("phase"), "heartbeat_epoch": worker.get("heartbeat_epoch"),
            "stage": progress.get("stage"), "step": progress.get("completed_steps"),
            "receipts": None if mock or not started else receipt_count(run), "scores": None if mock or not started else scores,
            "log": str(log)}


def initial_state(mock: bool, selected: tuple, selected_runs: tuple = RUNS) -> dict:
    frozen = verify()
    screening = read_json(ROOT / "screening" / "manifest.json")
    config = read_json(ROOT / "config.json")
    cases = {}
    for case_id in CASE_IDS:
        screen = screening["cases"][case_id]
        can_run = screen["status"] == "approved" or (mock and screen["status"] == "approved_offline_content_only")
        status = ("waiting" if case_id in selected else "locked") if can_run else screen["status"]
        task_status = status if status in {"skipped_risk", "provider_blocked"} else "waiting"
        cases[case_id] = {"status": status, "screening": screen["status"], "reason": screen.get("reason"),
            "tasks": {name: {"status": task_status, "reason": screen.get("reason") if task_status in EXCLUDED else None,
                             "model": config["lawyer_profiles"][name.split("_")[0]]["model"],
                             "effort": config["lawyer_profiles"][name.split("_")[0]]["effort"]} for name in selected_runs},
            "step": None, "receipts": None, "scores": None, "zip_verified": False}
    return {"schema": "court-dec6-fresh8-batch-v1", "freeze_version": frozen["version"], "mock": mock,
            "created_epoch": time.time(), "updated_epoch": time.time(), "selected_cases": list(selected),
            "selected_runs": list(selected_runs),
            "manager_pid": os.getpid(), "manager_status": "running", "cases": cases}


def write_state(state: dict) -> None:
    state["updated_epoch"] = time.time()
    atomic(STATE, state)
    atomic(PROGRESS, {"updated_epoch": state["updated_epoch"], "cases": {
        case_id: {key: row.get(key) for key in ("status", "step", "receipts", "scores", "zip_verified")}
        for case_id, row in state["cases"].items()}})


def require_ready(case_id, mock, freeze_version, run_name=None, worker=False):
    blocked = exclusion(case_id)
    if blocked:
        raise DispatchBlocked(blocked["status"], blocked["reason"])
    if mock:
        screen = read_json(ROOT / "screening" / "manifest.json").get("cases", {}).get(case_id, {})
        if screen.get("status") not in {"approved", "approved_offline_content_only"}:
            status = screen.get("status") if screen.get("status") in EXCLUDED else "skipped_risk"
            raise DispatchBlocked(status, screen.get("reason") or "screening_not_approved")
    else:
        from launch_gate import require_case_ready
        require_case_ready(case_id, freeze_version, run_name, worker)


def run_task(case_id: str, run_name: str, mock: bool, freeze_version: str, phase=None) -> dict:
    os.environ["COURT_CASE_ID"] = case_id
    os.environ["COURT_FORMAL_RUN"] = run_name
    os.environ["COURT_RUNTIME_STATE"] = str(ROOT / "runtime_state")
    if verify()["version"] != freeze_version:
        raise RuntimeError("frozen_source_hash_changed")
    require_ready(case_id, mock, freeze_version, run_name, worker=True)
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
                          fingerprint=freeze_version, effort=profile["effort"])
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
    text = str(error)
    if "provider_blocked" in text:
        return "provider_blocked", "provider_safety_refusal"
    if getattr(error, "code", None) == "blocked_dependency":
        return "blocked_dependency", "formal_service_binding_unverified"
    if "unknown_dispatch" in text:
        return "reconciliation_required", "unknown_dispatch_requires_reconciliation"
    if "formal" in text or "grader" in text or "scor" in text:
        return "grading_failure", str(getattr(error, "code", type(error).__name__))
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
        if previous.get("freeze_version") == frozen and previous.get("status") in TERMINAL - PREREQUISITES:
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


def safe_snapshot(case_id, run_name, mock):
    try:
        return task_snapshot(case_id, run_name, mock)
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        lock = worker_paths(case_id, run_name, mock)[1]
        try:
            active = lock_held(lock)
        except OSError:
            active = False
        return {"active": active, "pid": None, "step": None, "receipts": None,
                "scores": None, "observation_error": "case_state_unreadable"}


def refresh_case(state, case_id, mock):
    row = state["cases"][case_id]
    tasks = row["tasks"]
    for run_name, task in tasks.items():
        snapshot = safe_snapshot(case_id, run_name, mock)
        task.update(snapshot)
        if snapshot.get("observation_error") and not snapshot["active"]:
            task.update(status="environment_failure", reason="case_state_unreadable")
    for field in ("step", "receipts", "scores"):
        values = [task[field] for task in tasks.values() if task.get(field) is not None]
        row[field] = sum(values) if values else None
    row["active_processes"] = sum(task.get("active", False) for task in tasks.values())
    if row.get("finalization_outcome"):
        row.update(row["finalization_outcome"])
        return
    statuses = {task["status"] for task in tasks.values()}
    if row["active_processes"] or statuses & {"running", "starting"}:
        row.update(status="running", reason=None)
        return
    try:
        blocked = exclusion(case_id)
    except (OSError, ValueError, TypeError):
        row.update(status="environment_failure", reason="case_state_unreadable", score=None, exclude_from_aggregate=True)
        return
    if blocked:
        if not isinstance(blocked, dict) or blocked.get("status") not in EXCLUDED or not blocked.get("reason"):
            row.update(status="environment_failure", reason="case_state_unreadable", score=None, exclude_from_aggregate=True)
            return
        row.update(status=blocked["status"], reason=blocked["reason"], score=None, exclude_from_aggregate=True)
        return
    for status in ("retry_wait", "queued", "waiting"):
        if status in statuses:
            row.update(status=status, reason=None)
            return
    for status in ("skipped_risk", "provider_blocked", "reconciliation_required", "environment_failure",
                   "grading_failure", "blocked_history", "blocked_dependency", "agent_failure", "completed"):
        if status in statuses:
            reasons = [tasks[name].get("reason") for name in sorted(tasks) if tasks[name]["status"] == status]
            reason = next((value for value in reasons if value), None)
            row.update(status=status, reason=reason, exclude_from_aggregate=status not in SCORED)
            if status not in SCORED:
                row["score"] = None
            return
    row.update(status="environment_failure", reason="worker_outcome_invalid", score=None, exclude_from_aggregate=True)


def finalize_case(state, case_id, mock):
    row = state["cases"][case_id]
    if (row.get("zip_verified") or row["status"] not in TERMINAL or row["status"] == "delivery_failure"
            or row.get("active_processes")):
        return
    if not mock and row["status"] in SCORED and set(row["tasks"]) == set(RUNS):
        try:
            from scoring.formal import build_four_scores
            build_four_scores(ROOT / "cases" / case_id, mode="combined_rubric")
        except Exception:
            row["finalization_outcome"] = {"status": "grading_failure", "reason": "formal_grading_incomplete",
                                           "score": None, "exclude_from_aggregate": True}
            row.update(row["finalization_outcome"])
    def public_reason(value):
        return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", value) else None
    outcome = {"status": row["status"], "reason": public_reason(row.get("reason")),
               "tasks": {name: {"status": task["status"], "reason": public_reason(task.get("reason"))}
                         for name, task in row["tasks"].items()}}
    if row["status"] not in SCORED:
        outcome.update(score=None, exclude_from_aggregate=True)
    try:
        if package_case(case_id, mock, outcome=outcome)["zip_verified"] is not True:
            raise ValueError("delivery_verification_failed")
        row["zip_verified"] = True
    except Exception:
        row["evaluation_outcome"] = outcome
        row["finalization_outcome"] = {"status": "delivery_failure", "reason": "delivery_verification_failed",
                                       "score": None, "exclude_from_aggregate": True}
        row.update(row["finalization_outcome"])


def start_worker(case_id, run_name, mock):
    path, worker_lock, log = worker_paths(case_id, run_name, mock)
    log.parent.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, "-u", str(ROOT / "run_batch.py"), "--worker", case_id, run_name]
    if mock:
        command.append("--mock")
    with log.open("a", encoding="utf-8") as stream:
        return subprocess.Popen(command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                                stdout=stream, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)


def schedule_task(case_id, run_name, mock, version, row, child):
    task = row["tasks"][run_name]
    path, worker_lock, _ = worker_paths(case_id, run_name, mock)
    if lock_held(worker_lock) or (child is not None and child.poll() is None):
        task["status"] = "running"
        return "active"
    if row.get("finalization_outcome"):
        return None
    worker = read_json(path)
    if worker.get("freeze_version") == version and worker.get("status") not in {None, "running"}:
        task.update({key: value for key, value in worker.items() if key in {
            "status", "reason", "court_status", "grading_status", "ended_epoch", "failure_phase"}})
        if worker["status"] not in TERMINAL:
            task.update(status="environment_failure", reason="worker_outcome_invalid")
    if task["status"] in TERMINAL - PREREQUISITES:
        return None
    blocked = exclusion(case_id)
    if blocked:
        task.update(status=blocked["status"], reason=blocked["reason"])
        return None
    if unknown_dispatch(run_path(case_id, run_name, mock)):
        task.update(status="reconciliation_required", reason="unknown_dispatch_requires_reconciliation")
        return None
    if task["status"] in {"running", "starting"}:
        recoveries = task.get("recoveries", 0) + 1
        task.update(recoveries=recoveries, status="retry_wait", reason="worker_process_interrupted",
                    next_retry_epoch=time.time() + min(60, 2 ** min(recoveries, 6)))
    try:
        require_ready(case_id, mock, version, run_name)
    except Exception as error:
        status, reason = classify_failure(error)
        if (task.get("status"), task.get("reason")) != (status, reason):
            row["zip_verified"] = False
        task.update(status=status, reason=reason)
        return None
    if task.get("next_retry_epoch", 0) > time.time():
        return None
    if task["status"] in PREREQUISITES:
        row["zip_verified"] = False
    task.update(status="queued", reason=None)
    return "queued"


def run_foreground(mock: bool, selected: tuple, max_parallel: int, resume: bool, selected_runs: tuple = RUNS) -> int:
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
        state = existing or initial_state(mock, selected, selected_runs)
        if (state.get("freeze_version") != frozen["version"] or state.get("mock") != mock
                or tuple(state.get("selected_runs", RUNS)) != selected_runs):
            raise RuntimeError("resume_batch_identity_mismatch")
        state.update(manager_pid=os.getpid(), manager_status="running", max_parallel=max_parallel,
                     manager_process_identity=process_identity(os.getpid()), selected_cases=list(selected),
                     selected_runs=list(selected_runs))
        children = {}
        while True:
            active = 0
            rounds = [[] for _ in selected_runs]
            for position, case_id in enumerate(selected):
                queued = 0
                for rotation in range(len(selected_runs)):
                    run_name = selected_runs[(rotation + position) % len(selected_runs)]
                    row = state["cases"][case_id]
                    try:
                        action = schedule_task(case_id, run_name, mock, frozen["version"], row,
                                               children.get((case_id, run_name)))
                    except Exception:
                        row["tasks"][run_name].update(status="environment_failure", reason="case_state_unreadable")
                        continue
                    if action == "active":
                        active += 1
                    elif action == "queued":
                        rounds[queued].append((case_id, run_name))
                        queued += 1
            jobs = [job for wave in rounds for job in wave]
            for case_id, run_name in jobs[:max(0, max_parallel - active)]:
                task = state["cases"][case_id]["tasks"][run_name]
                try:
                    children[(case_id, run_name)] = start_worker(case_id, run_name, mock)
                except Exception:
                    task.update(status="environment_failure", reason="worker_start_failed")
                    continue
                task.update(status="starting", submitted_epoch=time.time())
                active += 1
            for case_id in selected:
                refresh_case(state, case_id, mock)
                finalize_case(state, case_id, mock)
            state["active_processes"] = sum(row.get("active_processes", 0) for row in state["cases"].values())
            state["manager_heartbeat_epoch"] = time.time()
            write_state(state)
            if not active and not jobs:
                break
            time.sleep(POLL_SECONDS)
        state["manager_status"] = "completed" if all(state["cases"][case_id]["status"] in TERMINAL for case_id in selected) else "waiting"
        write_state(state)
        build_aggregate(state)
    return 0


def background(mock: bool, selected: tuple, max_parallel: int, resume: bool, selected_runs: tuple = RUNS) -> dict:
    if lock_held(LOCK):
        return {"already_running": True, "pid": read_state().get("manager_pid")}
    command = [sys.executable, "-u", str(ROOT / "run_batch.py"), "--foreground",
               "--max-parallel", str(max_parallel), "--cases", ",".join(selected),
               "--runs", ",".join(selected_runs)]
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
    parser.add_argument("--runs", default=",".join(RUNS),
                        help="Comma-separated formal sessions; choose one for third-party single-lawyer mode.")
    parser.add_argument("--max-parallel", type=int, default=4)
    arguments = parser.parse_args()
    selected = tuple(dict.fromkeys(part for part in arguments.cases.split(",") if part))
    selected_runs = tuple(dict.fromkeys(part for part in arguments.runs.split(",") if part))
    if not selected or any(case_id not in CASE_IDS for case_id in selected):
        parser.error("--cases contains an unsupported case")
    if not selected_runs or any(run_name not in RUNS for run_name in selected_runs):
        parser.error("--runs contains an unsupported session")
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
        return run_foreground(arguments.mock, selected, arguments.max_parallel, not arguments.new, selected_runs)
    print(json.dumps(background(arguments.mock, selected, arguments.max_parallel, arguments.resume, selected_runs)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
