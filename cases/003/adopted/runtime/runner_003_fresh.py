#!/usr/bin/env python3
"""Fresh 003 only. Reuse native court, scoring, transport and worker functions."""
import argparse
import fcntl
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import case_runner as layout
if (layout.ROOT / layout.BASE).is_file():
    import _native_runtime_003 as native
else:
    import runner as native  # read-only import of the archived launcher

ROOT = layout.ROOT
CASE, NAME, PROTOCOL = layout.CASE, layout.NAME, layout.PROTOCOL
POLICY = layout.POLICY
LaunchError, invoke = native.LaunchError, native.invoke
CALIBRATIONS = native.RUNS[:2]
GRADERS = ("gpt", "seed")
TARGET = 85

def percent(value):
    return type(value) in (int, float) and 0 <= value <= 100 and math.isfinite(value)

def calibration_decision(reference, weak):
    """Decision on the native, one-decimal, two-grader means."""
    if not all(percent(v) for v in (reference, weak)):
        raise LaunchError("校准分数缺失、无效或超出 0–100；未放行正式运行。")
    weaker, met = weak < reference, reference >= TARGET
    warnings = [] if met else ["reference_below_target"]
    if not weaker: warnings.append("weak_not_lower_than_reference")
    return {"reference": reference, "weak": weak, "reference_minimum": TARGET,
            "weak_requirement": "strictly lower than reference",
            "environment": "scripted lawyer + MockRoles + live LLM jury",
            "reference_target_met": met, "allow_formal": weaker,
            "calibration_status": "blocked" if not weaker else ("score_targets_met" if met else "warning"),
            "warnings": warnings, "exploratory": weaker and not met,
            "continuation_policy": "record_warning_and_continue_exploratory" if weaker and not met else
                                   ("proceed" if weaker else "stop_before_formal")}

def score_path(case_root, name, grader):
    return case_root / "scores" / f"{native.run_id(name)}_{grader}.json"

def score_value(case_root, name, grader):
    """Validate native identity, complete rubric, N/A and native calculation. Never edit scores."""
    path = score_path(case_root, name, grader)
    try:
        s = layout.read(path)
        rubric = layout.read(case_root / "rubric/rubric.json")
        expected = {p["point_id"]: p["scoring"] for p in rubric["points"]}
        items = s["items"]
        good = (s["run_id"] == native.run_id(name) and s["grader"] == grader
                and isinstance(items, list) and len(items) == len(expected) and expected
                and {i["point_id"] for i in items} == set(expected))
        if not good: raise ValueError()
        for item in items:
            na, score, reason = item["na"], item["score"], item["reason"]
            source = "model" if expected[item["point_id"]] == "model" else "script"
            if (source != item["source"] or type(na) is not bool or
                    (na and (score is not None or source == "script")) or
                    (not na and (type(score) is not int or score not in (0, 1, 2))) or
                    not isinstance(reason, str) or not reason.strip() or
                    reason.strip() in ("grader_missing", "check_missing")):
                raise ValueError()
        applicable = [i["score"] for i in items if not i["na"]]
        severe = s["severe_errors"]
        if not applicable or not isinstance(severe, list) or any(not isinstance(x, str) for x in severe):
            raise ValueError()
        points = sum(applicable)
        maximum = 2 * len(applicable)
        totals = {"raw_denominator": len(items), "applicable_denominator": len(applicable),
                  "points": points, "max_points": maximum}
        if any(type(s[k]) is not int or s[k] != v for k, v in totals.items()): raise ValueError()
        penalty = min(0.2, 0.05 * len(severe))
        fraction = points / maximum
        checks = {"percent": round(100 * fraction, 1), "severe_penalty": penalty,
                  "final_percent": round(100 * max(0.0, fraction * (1 - penalty)), 1)}
        if any(not percent(s[k]) or s[k] != v for k, v in checks.items()): raise ValueError()
        return s["final_percent"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise LaunchError(f"原生评分不完整或无效：{path}；不重抽、不改分。") from exc

def main_score(case_root, name):
    return round(sum(score_value(case_root, name, grader) for grader in GRADERS) / 2, 1)

def require_job(state, job):
    if state["jobs"].get(job, {}).get("status") != "completed":
        raise LaunchError("发现未在本工作区完成的已有输出，不复用：" + job)

def require_unattempted(state, job):
    if job in state["jobs"]:
        raise LaunchError("已有任务记录但输出缺失；不重开庭、不重抽评分：" + job)

def finish_run(name, case_root, args, state):
    run_dir = case_root / "runs" / native.run_id(name)
    job = name + "_court"
    if run_dir.exists():
        require_job(state, job)
    else:
        require_unattempted(state, job)
        invoke(CASE, job, native.court_command(CASE, name), args, state)
    if not native.court_complete(CASE, name, case_root):
        raise LaunchError(f"庭审不完整，停止且不覆盖：{run_dir}")
    if layout.read(run_dir / "summary.json").get("run_id") != native.run_id(name):
        raise LaunchError("庭审记录与本次运行不匹配：" + name)
    for grader in GRADERS:
        job = name + "_grade_" + grader
        if score_path(case_root, name, grader).exists():
            require_job(state, job)
        else:
            require_unattempted(state, job)
            invoke(CASE, job, ["scripts/grade.py", "--run", "runs/" + native.run_id(name),
                                "--grader", grader], args, state)
        score_value(case_root, name, grader)
    return {"court": "completed", "primary_score_status": "completed", "grading": "completed",
            "quality_status": "included_in_native_merged_score", "main_score": main_score(case_root, name)}

def calibration_hashes(case_root):
    paths = []
    for name in CALIBRATIONS:
        run_dir = case_root / "runs" / native.run_id(name)
        paths.extend(f for f in run_dir.rglob("*") if f.is_file())
        paths.extend(score_path(case_root, name, grader) for grader in GRADERS)
    return {f.relative_to(ROOT).as_posix(): native.digest(f) for f in sorted(paths)}

def freeze(case, args, state):
    policy, marker = layout.verify_layout(ROOT, need_fresh=True)
    manifest = native.verify(ROOT)
    case_root = ROOT / "cases" / NAME
    record = ROOT / "launcher_runs" / NAME / "freeze.json"
    native_freeze = case_root / "rubric/freezes/rerun_v2.json"
    fields = {"protocol": PROTOCOL, "case": case, "workspace_id": marker["workspace_id"],
              "models": native.MODELS, "source_zip_sha256": manifest["source_zip_sha256"],
              "source_hashes": manifest["copied_files"],
              "launcher_hashes": {k: native.digest(ROOT / k) for k in (*layout.FRESH_FILES, POLICY)},
              "calibration": state["calibration"], "scoring_policy": manifest["scoring"],
              "fresh_policy": policy, "calibration_basis_sha256": calibration_hashes(case_root),
              "packy_base_url": os.environ["PACKY_BASE_URL"], "ark_base_url": os.environ["ARK_BASE_URL"]}
    if not state["calibration"]["allow_formal"]:
        raise LaunchError("校准被阻止，不冻结。")
    if record.exists() or native_freeze.exists() or "freeze_native" in state["jobs"]:
        require_job(state, "freeze_native")
        if not (record.is_file() and native_freeze.is_file()):
            raise LaunchError("已登记的冻结文件缺失；不补造冻结或重绑校准原件。")
    else:
        invoke(case, "freeze_native", ["scripts/freeze.py", "--label", "rerun_v2", "--final"], args, state)
    fields["native_freeze_sha256"] = native.digest(native_freeze)
    if record.exists():
        old = layout.read(record)
        if any(old.get(k) != v for k, v in fields.items()):
            raise LaunchError("本次校准原件、协议或冻结内容发生变化，停止正式运行。")
    else:
        native.write(record, {**fields, "frozen_at": native.now()})

def run_case(case, args):
    if case != CASE: raise LaunchError("本入口只适用于003。")
    _, marker = layout.verify_layout(ROOT, need_fresh=True)
    native.verify(ROOT)
    case_root = ROOT / "cases" / NAME
    out = ROOT / "launcher_runs" / NAME
    status = out / "status.json"
    base = {"protocol": PROTOCOL, "case": case, "workspace_id": marker["workspace_id"]}
    state = native.read(status, {**base, "jobs": {}})
    if any(state.get(k) != v for k, v in base.items()):
        raise LaunchError("运行状态不属于本工作区或协议，未启动。")
    if state.get("error"):
        state.setdefault("previous_stops", []).append({"message": state.pop("error"), "recorded_at": native.now()})
    try:
        invoke(case, "preflight-" + uuid.uuid4().hex[:10], None, args, state)
        for name in native.RUNS:
            if name == native.RUNS[2]:
                ref, weak = (main_score(case_root, n) for n in CALIBRATIONS)
                gate = calibration_decision(ref, weak)
                state.update({"calibration": gate, "exploratory": gate["exploratory"], "current_job": None})
                if not gate["allow_formal"]:
                    state["status"] = "calibration_blocked"
                    raise LaunchError(f"弱路径 {weak} 未严格低于参考 {ref}；不冻结、不启动正式庭审。")
                native.write(status, state)
                print(f"[校准] 参考 {ref}，弱路径 {weak}，目标 {TARGET}：" +
                      ("警告，探索性继续。" if gate["exploratory"] else "达到目标，正常继续。"), flush=True)
                freeze(case, args, state)
            outcome = finish_run(name, case_root, args, state)
            state.setdefault("runs", {})[name] = outcome
            native.write(status, state)
        state["status"] = "completed_with_calibration_warning" if state["exploratory"] else "completed"
        state["current_job"] = None
        print("[本题完成]", state["status"], flush=True)
    except BaseException as exc:
        if state.get("status") != "calibration_blocked": state["status"] = "stopped"
        state["error"] = native.redact(str(exc))
        raise
    finally:
        state["updated"] = native.now()
        native.write(status, state)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("prepare", "run", "status"))
    p.add_argument("--case", choices=(CASE,), default=CASE)
    p.add_argument("--foreground", action="store_true")
    p.add_argument("--codex-executable", default=os.environ.get("CODEX_EXECUTABLE") or shutil.which("codex"))
    args = p.parse_args()
    try:
        layout.verify_layout(ROOT, need_fresh=True)
        if args.command == "status":
            import json
            state = native.read(ROOT / "launcher_runs" / NAME / "status.json", {"status":"not_started"})
            print(json.dumps({"protocol":PROTOCOL, "cases":{CASE:state}}, ensure_ascii=False, indent=2))
            return 0
        native.verify(ROOT)
        if args.command == "prepare":
            print("[已准备] 003 新流程、策略、原生文件与来源哈希校验通过；未调用模型。")
            return 0
        if not args.codex_executable or not shutil.which(args.codex_executable):
            raise LaunchError("未找到 Codex CLI；请用 --codex-executable 指定。")
        native.credentials()
        directory = ROOT / "launcher_runs"
        directory.mkdir(exist_ok=True)
        if not args.foreground:
            cmd = [sys.executable, "-B", "-u", str(ROOT / layout.FRESH), "run", "--case", CASE,
                   "--foreground", "--codex-executable", args.codex_executable]
            with (ROOT / "pipeline.log").open("a") as log:
                child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                         start_new_session=True, env=os.environ.copy())
            print(f"[后台已提交] PID={child.pid}；请查看 pipeline.log。")
            return 0
        with (directory / "pipeline.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LaunchError("已有启动器运行；没有重复开庭。") from None
            native.write(directory / "process.json", {"pid": os.getpid(), "case": CASE,
                         "started": native.now(), "status": "running"})
            try: run_case(CASE, args)
            finally: native.write(directory / "process.json", {"pid": os.getpid(), "case": CASE,
                                  "finished": native.now(), "status": "exited"})
        return 0
    except Exception as exc:
        print("[停止]", native.redact(str(exc)), file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
