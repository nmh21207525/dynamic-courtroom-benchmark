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


def cycle(number: int, allow_recovery: bool, selected_cases=None) -> dict:
    frozen = verify()
    state = run_batch.read_state()
    manager_alive = run_batch.lock_held(run_batch.LOCK)
    recoverable = []
    finalization = []
    blocked = {}
    selected = selected_cases or state.get("selected_cases", list(run_batch.CASE_IDS))
    for case_id in selected:
        row = state.get("cases", {}).get(case_id, {})
        mock = state.get("mock", False)
        tasks = row.get("tasks", {name: {"status": "waiting"} for name in run_batch.RUNS})
        try:
            if row.get("status") in run_batch.TERMINAL - run_batch.PREREQUISITES:
                if not row.get("zip_verified") and row["status"] != "delivery_failure":
                    finalization.append(case_id)
                continue
            if exclusion(case_id):
                finalization.append(case_id)
                continue
            eligible = False
            for run_name, task in tasks.items():
                if task.get("status") in run_batch.TERMINAL - run_batch.PREREQUISITES:
                    continue
                worker_lock = run_batch.worker_paths(case_id, run_name, mock)[1]
                if not run_batch.lock_held(worker_lock) and run_batch.unknown_dispatch(run_batch.run_path(case_id, run_name, mock)):
                    blocked[case_id] = "unknown_dispatch_requires_reconciliation"
                    continue
                try:
                    run_batch.require_ready(case_id, mock, frozen["version"], run_name)
                    eligible = True
                except Exception as error:
                    blocked[case_id] = run_batch.classify_failure(error)[1]
            if not eligible:
                if row.get("status") not in run_batch.TERMINAL or not row.get("zip_verified"):
                    finalization.append(case_id)
                continue
            recoverable.append(case_id)
        except Exception as error:
            blocked[case_id] = run_batch.classify_failure(error)[1]
            if row.get("status") not in run_batch.TERMINAL or not row.get("zip_verified"):
                finalization.append(case_id)
    action = "none"
    started = None
    if allow_recovery and (recoverable or finalization) and not manager_alive:
        started = run_batch.background(state.get("mock", False), tuple(selected), state.get("max_parallel", 4), bool(state),
                                       tuple(state.get("selected_runs", run_batch.RUNS)))
        action = "manager_started"
    snapshots = {}
    for case_id in selected:
        snapshots[case_id] = {name: run_batch.safe_snapshot(case_id, name, state.get("mock", False))
                              for name in state.get("selected_runs", run_batch.RUNS)}
    record = {"cycle": number, "checked_epoch": time.time(), "pid": os.getpid(),
              "process_identity": run_batch.process_identity(os.getpid()), "freeze_version": frozen["version"],
              "freeze_verified": True, "manager_alive": manager_alive, "manager_start": started,
              "recoverable_cases": recoverable, "needs_finalization": finalization,
              "blocked_cases": blocked, "action": action,
              "active_processes": sum(task["active"] for tasks in snapshots.values() for task in tasks.values()),
              "tasks": snapshots}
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
