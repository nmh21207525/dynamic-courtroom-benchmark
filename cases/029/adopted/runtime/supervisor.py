#!/usr/bin/env python3
"""Detached singleton supervisor for frozen workers, receipts and recovery."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

import run_batch
from engine.portable_lock import fcntl
from freeze import ROOT, verify
from risk_gate import atomic, append, exclusion

STATE = ROOT / "runtime_state" / "batch.json"
HEARTBEAT = ROOT / "runtime_state" / "supervisor_heartbeat.json"
LOCK = ROOT / "runtime_state" / "supervisor.lock"


def inspect_cycle(number, allow_recovery, selected, frozen, state, manager_alive, can_persist):
    recoverable = []
    blocked = {}
    mock = state.get("mock", False)
    if can_persist:
        run_batch.write_state(state)
    for case_id in selected:
        row = run_batch.inspect_case(state, case_id, mock, allow_finalize=False, allow_reconcile=can_persist)
        if can_persist:
            run_batch.write_state(state)
            run_batch.finalize_case(state, case_id, mock)
        if row.get("scheduling_terminal") or row.get("evidence_validation_failed"):
            if row["status"] not in run_batch.FORMAL_FINISHED:
                blocked[case_id] = {"status": row["status"], "reason": row.get("reason"),
                                    "provider_scope": row.get("provider_scope")}
            continue
        tasks = row.get("tasks", {name: {"status": "waiting"} for name in run_batch.RUNS})
        eligible = False
        for run_name, task in tasks.items():
            if task.get("status") in run_batch.TERMINAL or task.get("status") in {"environment_failure", "grading_failure"}:
                continue
            path, worker_lock, log = run_batch.worker_paths(case_id, run_name, mock)
            held = run_batch.lock_held(worker_lock)
            pending_unknown = (run_batch.unknown_dispatch(run_batch.run_path(case_id, run_name, mock)) if can_persist and not held
                               else any(run_batch.run_path(case_id, run_name, mock).rglob("unknown_dispatch.json")))
            if not held and pending_unknown:
                blocked[case_id] = "unknown_dispatch_requires_reconciliation"
                continue
            try:
                run_batch.require_ready(case_id, mock, frozen["version"], run_name)
            except Exception as error:
                status, reason = run_batch.classify_failure(error)
                blocked[case_id + '/' + run_name] = {"status": status, "reason": reason}
                if can_persist and not task.get("active"):
                    task.update(status=status, reason=reason)
                    run_batch.update_conclusion(row)
            else:
                eligible = True
        if eligible:
            recoverable.append(case_id)
    action = "none"
    snapshots = {}
    for case_id in selected:
        row = state["cases"][case_id]
        snapshots[case_id] = {name: {key: task.get(key) for key in
            ("active", "pid", "phase", "stage", "step", "receipts", "scores", "status", "reason", "execution_status", "heartbeat_epoch", "log")}
            for name, task in row["tasks"].items()}
    if can_persist:
        state["supervisor_checked_epoch"] = time.time()
        state["manager_status"] = "terminal" if all(state["cases"][case_id].get("scheduling_terminal") for case_id in selected) else "waiting"
        state["formal_evaluation_completed"] = all(state["cases"][case_id].get("formal_evaluation_completed") for case_id in selected)
        run_batch.write_state(state)
        run_batch.build_aggregate(state)
    record = {"cycle": number, "checked_epoch": time.time(), "pid": os.getpid(),
              "process_identity": run_batch.process_identity(os.getpid()), "freeze_version": frozen["version"],
              "freeze_verified": True, "manager_alive": manager_alive, "manager_start": None,
              "recoverable_cases": recoverable, "blocked_cases": blocked, "action": action,
              "active_processes": sum(bool(task.get("active")) for tasks in snapshots.values() for task in tasks.values()),
              "tasks": snapshots, "case_conclusions": {case_id: row.get("terminal_conclusion") for case_id, row in state.get("cases", {}).items()}}
    return record


def cycle(number: int, allow_recovery: bool, selected_cases=None) -> dict:
    frozen = verify()
    run_batch.LOCK.parent.mkdir(parents=True, exist_ok=True)
    with run_batch.LOCK.open("a+") as stream:
        can_persist = False
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            can_persist = True
        except BlockingIOError:
            pass
        try:
            state = run_batch.read_state()
            selected = selected_cases or state.get("selected_cases", list(run_batch.CASE_IDS))
            if not state:
                state = run_batch.initial_state(False, tuple(selected))
            if state.get("freeze_version") != frozen["version"]:
                raise RuntimeError("supervisor_batch_freeze_mismatch")
            record = inspect_cycle(number, allow_recovery, selected, frozen, state, not can_persist, can_persist)
        finally:
            if can_persist:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    if allow_recovery and record["recoverable_cases"] and can_persist:
        record["manager_start"] = run_batch.background(state.get("mock", False), tuple(selected), state.get("max_parallel", 4), True)
        record["action"] = "manager_started"
    atomic(HEARTBEAT, record)
    append(ROOT / "runtime_state" / "supervisor_audit.jsonl", record)
    return record


def serve(interval, cycles, allow_recovery, selected_cases=None):
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a+") as stream:
        try:
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"already_running": True, "heartbeat": str(HEARTBEAT)}
        count = 0
        while cycles == 0 or count < cycles:
            count += 1
            try:
                record = cycle(count, allow_recovery, selected_cases)
            except Exception as error:
                record = {"cycle": count, "checked_epoch": time.time(), "pid": os.getpid(),
                          "action": "supervision_error_no_dispatch", "error": type(error).__name__,
                          "freeze_verified": False}
                atomic(HEARTBEAT, record)
                append(ROOT / "runtime_state" / "supervisor_audit.jsonl", record)
            print(json.dumps(record, ensure_ascii=False), flush=True)
            if cycles == 0 or count < cycles:
                time.sleep(interval)
    return {"cycles": count}


def background(interval, allow_recovery, selected_cases=None):
    if run_batch.lock_held(LOCK):
        return {"already_running": True, "heartbeat": str(HEARTBEAT)}
    command = [sys.executable, "-u", str(ROOT / "supervisor.py"), "--interval", str(interval)]
    if selected_cases:
        command.extend(["--cases", ",".join(selected_cases)])
    if not allow_recovery:
        command.append("--no-recovery")
    log = ROOT / "runtime_state" / "supervisor.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as stream:
        process = subprocess.Popen(command, cwd=str(ROOT), stdin=subprocess.DEVNULL,
                                   stdout=stream, stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
    record = {"pid": process.pid, "started_epoch": time.time(), "log": str(log), "heartbeat": str(HEARTBEAT)}
    atomic(ROOT / "runtime_state" / "supervisor.pid", record)
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", action="store_true")
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument("--cycles", type=int, default=0)
    parser.add_argument("--no-recovery", action="store_true")
    parser.add_argument("--cases", default=None)
    arguments = parser.parse_args()
    if arguments.interval < 1 or arguments.cycles < 0:
        parser.error("interval must be positive and cycles nonnegative")
    selected = tuple(arguments.cases.split(",")) if arguments.cases else None
    if selected and any(case_id not in run_batch.CASE_IDS for case_id in selected):
        parser.error("unsupported case")
    if arguments.start:
        print(json.dumps(background(arguments.interval, not arguments.no_recovery, selected)))
    else:
        serve(arguments.interval, arguments.cycles, not arguments.no_recovery, selected)


if __name__ == "__main__":
    main()
