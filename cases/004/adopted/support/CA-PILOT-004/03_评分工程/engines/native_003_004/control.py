#!/usr/bin/env python3
"""Portable control: native trials, split 003 scoring and unchanged 004 scoring.

No API request is made by prepare, status, stop or --help. Preflight/run/resume
can make paid requests. Resume reuses completed jobs only, not partial trials.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

import runner

ROOT = Path(__file__).resolve().parent


def acquire_idle():
    (ROOT / "launcher_runs").mkdir(exist_ok=True)
    lock = (ROOT / "launcher_runs/pipeline.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise runner.LaunchError("已有任务运行；请先查看status，不要重复提交。")
    return lock


def active():
    path = ROOT / "launcher_runs/pipeline.lock"
    if not path.exists():
        return False
    with path.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True


def register_exploratory_policy():
    """Record the previously chosen warning-and-continue policy for a fresh run.

    The 85 target, weak-path condition, scores and case source are not altered.
    Existing policy files are only verified by the original continuation runner.
    """
    path = ROOT / "launcher_runs/003_Moore/continuation_policy.json"
    if path.exists():
        if runner.read(path, {}).get("scoring_protocol") != runner.SCORING_PROTOCOL_003:
            raise runner.LaunchError("003已有旧校准继续策略；请使用新的工作目录。")
        return
    basis = {}
    case_root = ROOT / "cases/003_Moore"
    for name in ("calibration_reference", "calibration_weak"):
        if runner.court_complete("003", name, case_root) and runner.primary_003_complete(name, case_root):
            rels = [case_root / "runs" / runner.run_id(name) / "summary.json"]
            rels.append(runner.split_path(case_root, name, "primary.json"))
            basis.update({str(p.relative_to(ROOT)): runner.digest(p) for p in rels})
    runner.write(path, {
        "policy_id": "003-split-primary-reference-below-target-exploratory-1",
        "scoring_protocol": runner.SCORING_PROTOCOL_003,
        "registered_at": runner.now(),
        "continuation_launcher_sha256": runner.digest(ROOT / "runner_003_continue.py"),
        "original_launcher_sha256": runner.digest(ROOT / "runner.py"),
        "preserved_basis_hashes": basis,
        "source_manifest_sha256": runner.digest(ROOT / "source_manifest.json"),
        "reference_target": 85,
        "weak_must_be_strictly_lower_than_reference": True,
        "policy": "record_warning_and_continue_exploratory",
        "reason": "New 003 split-primary protocol; preserve 85 target and explicit exploratory continuation. Historical merged scores remain archived and are not calibration inputs.",
        "scores_or_rubric_changed": False,
    })


def preflight(args):
    runner.verify()
    runner.credentials()
    with acquire_idle():
        directory = ROOT / "launcher_runs" / ("preflight-" + uuid.uuid4().hex[:12])
        directory.mkdir()
        case = "004" if args.case == "both" else args.case
        cmd = [sys.executable, "-I", str(ROOT / "worker.py"),
               "--case-root", str(ROOT / "cases" / runner.CASE_NAMES[case]),
               "--transport-log", str(directory / "transport.jsonl"),
               "--result", str(directory / "result.json"),
               "--codex-executable", args.codex_executable, "--preflight"]
        result = subprocess.run(cmd)
        print("[接口报告]", directory / "preflight.json", flush=True)
        return result.returncode


def execute(args):
    runner.verify()
    for case in runner.chosen(args.case):
        runner.assert_scoring_compatible(case)
    runner.credentials()
    with acquire_idle():
        # The marker is cleared only by an explicit new run/resume on an idle engine.
        (ROOT / "launcher_runs/stop_requested.json").unlink(missing_ok=True)
    if not args.foreground:
        command = [sys.executable, "-u", str(ROOT / "control.py"), args.command,
                   "--case", args.case, "--foreground", "--codex-executable", args.codex_executable]
        if args.strict_calibration:
            command.append("--strict-calibration")
        log = ROOT / "pipeline.log"
        with log.open("a", encoding="utf-8") as stream:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=stream,
                                    stderr=subprocess.STDOUT, start_new_session=True,
                                    env=os.environ.copy())
        print(f"[后台已提交] PID={proc.pid}；日志：{log}；请用status核对是否已开始。", flush=True)
        return 0
    for case in runner.chosen(args.case):
        if (ROOT / "launcher_runs/stop_requested.json").exists():
            print("[已停止] 完整作业边界；尚未启动下一题。", flush=True)
            return 0
        script = "runner.py"
        if case == "003" and not args.strict_calibration:
            register_exploratory_policy()
            script = "runner_003_continue.py"
        command = [sys.executable, "-u", str(ROOT / script), "run", "--case", case,
                   "--foreground", "--codex-executable", args.codex_executable]
        code = subprocess.run(command).returncode
        if code:
            return code
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "status", "preflight", "run", "resume", "stop"))
    parser.add_argument("--case", choices=("003", "004", "both"), default="both")
    parser.add_argument("--foreground", action="store_true", help="当前终端运行；默认后台")
    parser.add_argument("--codex-executable", default=os.environ.get("CODEX_EXECUTABLE") or "codex")
    parser.add_argument("--strict-calibration", action="store_true", help="003也使用参考>=85的停止规则；默认沿用已交付003探索性策略")
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            runner.prepare()
            return 0
        if args.command == "status":
            result = {"engine": "native_003_004", "active": active(),
                      "stop_requested": (ROOT / "launcher_runs/stop_requested.json").exists(),
                      "resume_scope": "completed_jobs_only; partial trials are preserved and require separate intervention",
                      "cases": {case: runner.read(ROOT / "launcher_runs" / runner.CASE_NAMES[case] / "status.json", {"status": "not_started"})
                                for case in runner.chosen(args.case)},
                      "log": str(ROOT / "pipeline.log")}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "stop":
            runner.write(ROOT / "launcher_runs/stop_requested.json", {"requested_at": runner.now(), "scope": "engine", "policy": "after_current_native_job"})
            print("[停止已登记] 当前完整庭审或评分作业结束后停止；不会杀掉正在写入的进程。status仍可能显示active，直至该作业返回。", flush=True)
            return 0
        if args.command == "preflight":
            return preflight(args)
        return execute(args)
    except (runner.LaunchError, OSError, ValueError) as error:
        print("[停止]", runner.redact(str(error)), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
