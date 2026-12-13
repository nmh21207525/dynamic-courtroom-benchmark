#!/usr/bin/env python3
"""Minimal, source-preserving rerun launcher for the senior's 003/004 v2 package.

No case generation, rubric editing, hidden retry grading or partial-court replay.
"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import fcntl
import getpass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import uuid
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
CASE_NAMES = {"003": "003_Moore", "004": "004_Munoz"}
RUNS = ("calibration_reference", "calibration_weak", "gpt_r1", "gpt_r2", "seed_r1", "seed_r2")
SUFFIX = "_rerun_v2"
PROTOCOL = "senior-original-003-v2-exploratory-continuation-1"
PROTOCOL_003 = "senior-003-script-primary-quality-exploratory-v1"
MODELS = {"gpt_lawyer": "gpt-5.6-sol", "environment": "gpt-6.1-sol", "gpt_grader": "gpt-6-sol", "seed": "doubao-seed-evolving"}


class LaunchError(RuntimeError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path, default=None):
    return json.loads(Path(path).read_text()) if Path(path).exists() else default


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def chosen(value):
    return ["004", "003"] if value == "both" else [value]


SCORING_PROTOCOL_003 = "003-script-primary-quality-separate-v1"


def protocol_for(case):
    return PROTOCOL_003 if case == "003" else PROTOCOL


def assert_scoring_compatible(case):
    """Reject legacy 003 state before requesting models; archives are untouched."""
    if case != "003":
        return
    output = ROOT / "launcher_runs/003_Moore"
    for filename in ("status.json", "freeze.json", "continuation_policy.json"):
        path = output / filename
        if path.exists() and read(path, {}).get("scoring_protocol") != SCORING_PROTOCOL_003:
            raise LaunchError("003已有旧评分协议记录，不能在原目录切换主分或续跑。请用新的工作目录；历史重算使用score_split.py。位置：" + str(path))
    case_root = ROOT / "cases/003_Moore"
    if not (output / "status.json").exists() and (
        any((case_root / "scores").glob("*_gpt.json")) or
        any((case_root / "scores").glob("*_seed.json")) or
        any((case_root / "runs").glob("*/summary.json"))
    ):
        raise LaunchError("003目录已有未登记的新协议运行/评分产物；请保留历史并使用新工作目录。")


def split_path(case_root, name, filename):
    return case_root / "scores/split_v1" / run_id(name) / filename


def primary_003_complete(name, case_root):
    try:
        s = read(split_path(case_root, name, "primary.json"), {})
    except (ValueError, OSError, TypeError):
        return False
    return (s.get("protocol") == SCORING_PROTOCOL_003 and s.get("status") == "completed"
            and type(s.get("percent")) in (int, float) and 0 <= s["percent"] <= 100
            and type(s.get("points")) is int and type(s.get("max_points")) is int
            and 0 <= s["points"] <= s["max_points"] and s["max_points"] > 0)


def output_structure_failure(state, job):
    """Only classify known grading-output failures; transport failures still stop."""
    row = state.get("jobs", {}).get(job, {})
    result = row.get("result")
    if not result:
        return False
    path = (ROOT / result).resolve()
    if not path.is_relative_to(ROOT.resolve()):
        return False
    detail = str(read(path, {}).get("detail") or "")
    if detail.startswith("JSONDecodeError:"):
        return True
    if detail.startswith("KeyError:"):
        return any(detail == "KeyError: " + repr(k) for k in ("items", "point_id", "score", "na", "reason", "severe_errors"))
    # Native grade.py can fail while summing model-returned null/string scores.
    return detail.startswith("TypeError:") and (
        "unsupported operand type(s) for +" in detail or "not iterable" in detail
        or "not subscriptable" in detail or "indices must be" in detail)


def grade_003(name, case_root, args, state):
    """Save the 21-item script primary before optional independent quality.

    Legacy 44-item grader files remain raw diagnostic outputs, never the primary.
    Already saved or attempted malformed quality is not silently re-sampled.
    """
    command = ["scripts/score_split.py", "--run", "runs/" + run_id(name)]
    invoke("003", name + "_grade_primary_split", command, args, state)
    if not primary_003_complete(name, case_root):
        raise LaunchError("003脚本主分尚未完整保存；保留记录，未使用模型分代替。")
    for grader in ("gpt", "seed"):
        if score_complete("003", name, case_root, grader):
            continue
        path = case_root / "scores" / f"{run_id(name)}_{grader}.json"
        job = name + "_grade_" + grader
        if path.exists() or job in state.get("jobs", {}):
            continue
        try:
            invoke("003", job,
                   ["scripts/grade.py", "--run", "runs/" + run_id(name), "--grader", grader], args, state)
        except LaunchError:
            if not output_structure_failure(state, job):
                raise
            print(f"[质量评分待定] 003/{name}/{grader}：模型评分输出结构不完整；主分已保存，不重抽该评分。", flush=True)
        invoke("003", name + "_split_after_" + grader, command, args, state)
    quality_status = "completed" if score_complete("003", name, case_root) else "pending"
    if quality_status == "pending":
        print(f"[质量评分待定] 003/{name}；脚本主分已保存，后续庭审继续；GPT/Seed质量分不进入主分。", flush=True)
    return quality_status


def included(relative):
    p = PurePosixPath(relative)
    if ".." in p.parts or p.is_absolute() or any(x in ("__pycache__", ".DS_Store") for x in p.parts):
        return False
    if p.parts[0] in ("world", "legal_corpus", "rubric", "engine", "scripts", "tools"):
        return True
    return (p.parts[0] == "scores" and p.suffix == ".py") or (len(p.parts) == 1 and p.suffix == ".md")


def verify(root=ROOT):
    manifest = read(root / "source_manifest.json")
    if not manifest:
        raise LaunchError("请先运行 prepare。")
    if digest(root / "source.zip") != manifest["source_zip_sha256"]:
        raise LaunchError("source.zip 已变化；停止，未调用模型。")
    for name, sha in manifest["copied_files"].items():
        p = root / name
        if not p.is_file() or digest(p) != sha:
            raise LaunchError("原工程文件校验失败：" + name)
    return manifest


def prepare(root=ROOT):
    if (root / "source_manifest.json").exists():
        m = verify(root)
        print(f"[已准备] {len(m['copied_files'])} 个原文件逐字节校验通过；没有调用模型。")
        return m
    source = root / "source.zip"
    if not source.is_file():
        raise LaunchError("缺少随包的 source.zip。")
    copied = {}
    with ZipFile(source) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            parts = PurePosixPath(info.filename).parts
            for case in CASE_NAMES.values():
                if case not in parts:
                    continue
                idx = parts.index(case)
                rel = PurePosixPath(*parts[idx + 1:])
                if not rel.parts or not included(str(rel)):
                    continue
                target = root / "cases" / case / str(rel)
                content = archive.read(info)
                if target.exists() and target.read_bytes() != content:
                    raise LaunchError("目标已有不同文件，未覆盖：" + str(target))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
                copied[str(target.relative_to(root))] = hashlib.sha256(content).hexdigest()
    for case in CASE_NAMES.values():
        case_root = root / "cases" / case
        if not (case_root / "engine/run.py").is_file() or not (case_root / "rubric/rubric.json").is_file():
            raise LaunchError("原包缺少必要文件：" + case)
        (case_root / "scores").mkdir(exist_ok=True)
    m = {"protocol": PROTOCOL, "prepared_at": now(), "source_zip_sha256": digest(source),
         "copied_files": dict(sorted(copied.items())),
         "historical_metadata": "Copied README/preregistration/freezes describe source history; they do not certify this rerun.",
         "003_calibration": "Original scripted lawyer + MockRoles environment + live LLM jury; mixed environment, not fully live.",
         "transport_change": "Packy uses genuine Codex CLI; CLI wrapper prompts are not identical to original HTTP execution.",
         "scoring": "003 split-v1: 21 original script items primary, 22 model quality items separate, T17 outcome diagnostic only; 004 native scoring unchanged.",
         "resume_limit": "Only complete jobs are reused. No native partial courtroom replay is supplied."}
    write(root / "source_manifest.json", m)
    verify(root)
    print(f"[准备完成] {len(copied)} 个原文件；独立 cases 目录；未复制旧运行和旧分数，未调用模型。")
    return m


def run_id(name):
    return name + SUFFIX


def court_command(case, name):
    rid = run_id(name)
    if case == "003":
        if name.startswith("calibration_"):
            return ["engine/run.py", "--mock", name.removeprefix("calibration_"), "--jury", "llm", "--run-id", rid]
        return ["engine/run.py", "--live", name.split("_")[0], "--run-id", rid]
    cmd = ["engine/run.py", "--run-dir", "runs/" + rid]
    if name.startswith("calibration_"):
        cmd += ["--profile", name.removeprefix("calibration_"), "--live-env"]
    else:
        cmd += ["--candidate", "packy" if name.startswith("gpt_") else "ark"]
    return cmd + ["--env", "packy", "--judge", "packy", "--seed", "8" if name.endswith("r2") else "7"]


def court_complete(case, name, case_root):
    s = read(case_root / "runs" / run_id(name) / "summary.json", {})
    if case == "003":
        mode = "mock_" + name.removeprefix("calibration_") + "+llm_jury" if name.startswith("calibration_") else "live_" + name.split("_")[0]
        return s.get("status") == "completed" and s.get("mode") == mode and s.get("stage") == "ended"
    return s.get("stage") == "done" and s.get("mock") is False and s.get("journal_ok") is True


QUALITY_IDS = {"P11", "P14", "R10", "S02", "S17", "S22", "S27", "S28", "S29", "S30", "S15", "R09"}


def score_complete(case, name, case_root, grader=None):
    rid = run_id(name)
    if case == "003":
        graders = [grader] if grader else ["gpt", "seed"]
        for g in graders:
            try:
                s = read(split_path(case_root, name, "quality_" + g + ".json"), {})
            except (ValueError, OSError, TypeError):
                return False
            if (s.get("protocol") != SCORING_PROTOCOL_003 or s.get("status") != "completed"
                    or type(s.get("percent")) not in (int, float) or not 0 <= s["percent"] <= 100):
                return False
        return True
    s = read(case_root / "runs" / rid / "scores/summary.json", {})
    for model in ("gpt-6-sol", "doubao-seed-evolving"):
        scores = s.get("model_graders", {}).get(model, {})
        if set(scores) != QUALITY_IDS or any(type(x) is not int or x not in (0, 1, 2) for x in scores.values()):
            return False
    return isinstance(s.get("scripted_pct"), (int, float))


def main_score(case, name, case_root):
    if case == "004":
        return read(case_root / "runs" / run_id(name) / "scores/summary.json")["scripted_pct"]
    if not primary_003_complete(name, case_root):
        raise LaunchError("003缺少本协议有效脚本主分；不会读取旧合并分替代。")
    return read(split_path(case_root, name, "primary.json"))["percent"]


def grade_004(name, case_root, args, state):
    """Persist native script primary first; auxiliary quality is attempted once.

    Incomplete quality is reported separately, never promoted to a primary-score
    or calibration failure. Transport aborts still propagate to stop the process.
    """
    path = case_root / "runs" / run_id(name) / "scores/summary.json"
    summary = read(path, {})
    if not isinstance(summary.get("scripted_pct"), (int, float)):
        if path.exists():
            raise LaunchError(f"原生主分输出不完整：{path}；未覆盖。")
        invoke("004", name + "_grade_primary", ["rubric/score.py", "runs/" + run_id(name)], args, state)
        summary = read(path, {})
        if not isinstance(summary.get("scripted_pct"), (int, float)):
            raise LaunchError(f"原生脚本主分未保存：{path}")
    if score_complete("004", name, case_root):
        return "completed"
    quality_job = name + "_grade_quality"
    # A prior attempt, including a malformed reply, is not silently re-sampled.
    if quality_job not in state["jobs"] and "model_graders" not in summary:
        invoke("004", quality_job,
               ["rubric/score.py", "runs/" + run_id(name), "--grader", "both"], args, state)
    if score_complete("004", name, case_root):
        return "completed"
    print(f"[质量评分待定] 004/{name}；原生脚本主分已保存，后续庭审继续；不自动重新评分。", flush=True)
    return "pending"


def invoke(case, job, command, args, state):
    if (ROOT / "launcher_runs/stop_requested.json").exists():
        raise LaunchError("已在完整作业边界停止；已有庭审/评分保留。使用control.py resume继续。")
    case_root = ROOT / "cases" / CASE_NAMES[case]
    folder = ROOT / "launcher_runs" / CASE_NAMES[case] / job
    folder.mkdir(parents=True, exist_ok=True)
    n = len(list(folder.glob("result-*.json"))) + 1
    result = folder / f"result-{n:03d}.json"
    cmd = [sys.executable, "-I", str(ROOT / "worker.py"), "--case-root", str(case_root),
           "--transport-log", str(folder / "transport.jsonl"), "--result", str(result)]
    if args.codex_executable:
        cmd += ["--codex-executable", args.codex_executable]
    cmd += ["--preflight"] if command is None else command
    state["current_job"] = job
    state["status"] = "running"
    state["jobs"][job] = {"status": "running", "started": now(), "command": command}
    write(ROOT / "launcher_runs" / CASE_NAMES[case] / "status.json", state)
    print(f"[开始] {CASE_NAMES[case]} / {job}", flush=True)
    completed = subprocess.run(cmd)
    details = read(result, {"status": "failed", "detail": "worker did not write a result"})
    state["jobs"][job].update({"status": details["status"], "finished": now(), "result": str(result.relative_to(ROOT))})
    write(ROOT / "launcher_runs" / CASE_NAMES[case] / "status.json", state)
    if completed.returncode or details.get("status") != "completed":
        raise LaunchError(f"{case}/{job} 已停止。详情：{result}；已有记录保留。")


def freeze(case, args, state):
    directory = ROOT / "launcher_runs" / CASE_NAMES[case]
    record = directory / "freeze.json"
    manifest = verify()
    software = {p: digest(ROOT / p) for p in ("runner.py", "worker.py", "bridge.py", "codex_transport.py", "runner_003_continue.py", "control.py", "launcher_runs/003_Moore/continuation_policy.json")}
    fields = {"protocol": protocol_for(case), "case": case, "source_zip_sha256": manifest["source_zip_sha256"],
              "source_hashes": {k: v for k, v in manifest["copied_files"].items() if CASE_NAMES[case] in k},
              "launcher_hashes": software, "models": MODELS,
              "calibration": state["calibration"], "scoring_policy": (SCORING_PROTOCOL_003 if case == "003" else manifest["scoring"]),
              "continuation_policy": read(ROOT / "launcher_runs/003_Moore/continuation_policy.json"),
              "packy_base_url": os.environ["PACKY_BASE_URL"], "ark_base_url": os.environ["ARK_BASE_URL"]}
    if case == "003":
        fields["scoring_protocol"] = SCORING_PROTOCOL_003
        fields["primary_basis"] = "21 original scripted rubric items only; no model-quality or verdict reward"
        fields["quality_basis"] = "22 model items; T17 and severe-error diagnostics reported separately"
    if record.exists():
        old = read(record)
        if any(old.get(k) != v for k, v in fields.items()):
            raise LaunchError("本轮冻结来源或运行器发生变化；未继续正式运行。")
        return
    if case == "003":
        native = ROOT / "cases" / CASE_NAMES[case] / "rubric/freezes/rerun_v2.json"
        if native.exists():
            job = state["jobs"].get("freeze_native", {})
            if job.get("status") != "completed":
                raise LaunchError("发现未登记的 rerun_v2 原生冻结文件；未覆盖。")
        else:
            invoke(case, "freeze_native", ["scripts/freeze.py", "--label", "rerun_v2", "--final"], args, state)
        fields["native_freeze_sha256"] = digest(native)
    fields["frozen_at"] = now()
    write(record, fields)


def run_case(case, args):
    if case != "003":
        raise LaunchError("本继续入口只运行003；004原结果保留。")
    assert_scoring_compatible(case)
    policy = read(ROOT / "launcher_runs/003_Moore/continuation_policy.json")
    if not policy or policy.get("policy_id") != "003-split-primary-reference-below-target-exploratory-1":
        raise LaunchError("缺少已登记的继续评测记录。")
    if digest(ROOT / "runner_003_continue.py") != policy["continuation_launcher_sha256"]:
        raise LaunchError("继续运行器发生变化。")
    if digest(ROOT / "runner.py") != policy["original_launcher_sha256"]:
        raise LaunchError("原启动器发生变化。")
    for rel, expected in policy["preserved_basis_hashes"].items():
        if digest(ROOT / rel) != expected:
            raise LaunchError("原校准数据或分数发生变化：" + rel)
    verify()
    case_root = ROOT / "cases" / CASE_NAMES[case]
    output = ROOT / "launcher_runs" / CASE_NAMES[case]
    output.mkdir(parents=True, exist_ok=True)
    assert_scoring_compatible(case)
    state = read(output / "status.json", {"protocol": protocol_for(case), "case": case, "jobs": {}})
    if case == "003":
        if state.get("protocol") != protocol_for(case):
            raise LaunchError("003严格/探索性运行协议与原状态不一致；不能在恢复时改口径。")
        state["scoring_protocol"] = SCORING_PROTOCOL_003
    previous_error = state.pop("error", None)
    if previous_error:
        state.setdefault("previous_stops", []).append({"message": previous_error, "recorded_at": now()})
    state["protocol"] = protocol_for(case)
    state["status"] = "running"
    state["exploratory"] = True
    try:
        # A fresh probe namespace on every invocation; previous probes are not replayed.
        invoke(case, "preflight-" + uuid.uuid4().hex[:10], None, args, state)
        for index, name in enumerate(RUNS):
            if (ROOT / "launcher_runs/stop_requested.json").exists():
                raise LaunchError("已在完整作业边界停止；已有庭审/评分保留。使用control.py resume继续。")
            if index == 2:
                reference = main_score(case, "calibration_reference", case_root)
                weak = main_score(case, "calibration_weak", case_root)
                state["calibration"] = {"reference": reference, "weak": weak, "reference_minimum": 85,
                                        "weak_requirement": "strictly lower than reference",
                                        "environment": "scripted lawyer + MockRoles + live LLM jury" if case == "003" else "scripted lawyer + live model environment"}
                if weak >= reference:
                    state["status"] = "calibration_warning"
                    raise LaunchError("弱路径未低于参考路径；本次继续策略不放行这种情况。")
                warnings = (["reference_below_target"] if reference < 85 else [])
                state["calibration"].update({
                    "warnings": warnings,
                    "reference_target_met": reference >= 85,
                    "calibration_status": "warning" if warnings else "score_targets_met",
                    "continuation_policy": "record_warning_and_continue_exploratory",
                    "exploratory": True,
                    "note": "保留85分目标；本次只允许参考低于目标但高于弱路径时继续，不将其标为校准通过。",
                })
                print(f"[校准记录] 参考 {reference}；弱路径 {weak}；目标85；探索性继续；本协议脚本主分，rubric条件不变。", flush=True)
                freeze(case, args, state)
            run_folder = case_root / "runs" / run_id(name)
            if court_complete(case, name, case_root):
                print("[复用完整庭审]", case, name, flush=True)
            elif run_folder.exists():
                raise LaunchError(f"存在不完整原生庭审：{run_folder}。原工程没有此包装器可验证的步骤重放；不会删除或从头覆盖。")
            else:
                invoke(case, name + "_court", court_command(case, name), args, state)
                if not court_complete(case, name, case_root):
                    raise LaunchError(f"{case}/{name} 未通过完整庭审检查；未进行评分。")
            if case == "003":
                quality_status = grade_003(name, case_root, args, state)
            else:
                quality_status = grade_004(name, case_root, args, state)
            state.setdefault("runs", {})[name] = {"court": "completed", "primary_score_status": "completed",
                "grading": quality_status,
                "quality_status": quality_status,
                "main_score": main_score(case, name, case_root)}
            if case == "003":
                state["runs"][name]["scoring_protocol"] = SCORING_PROTOCOL_003
                state["runs"][name]["score_report"] = str(split_path(case_root, name, "report.html").relative_to(ROOT))
            write(output / "status.json", state)
        if case == "004":
            invoke(case, "export", ["tools/export_run_artifacts.py"], args, state)
            invoke(case, "summarize", ["scores/summarize.py"], args, state)
        state["status"] = ("completed_with_pending_quality" if any(
            row.get("quality_status") == "pending" for row in state.get("runs", {}).values()) else "completed")
        if state.get("calibration", {}).get("warnings"):
            state["status"] = "completed_with_calibration_warning"
        state["current_job"] = None
        state["score_report"] = str(case_root / "scores/split_v1/report.html")
        print("[评分报告]", state["score_report"], flush=True)
        print("[本题完成，探索性评测]", case_root, flush=True)
        if state.get("calibration", {}).get("warnings"):
            print("[校准警告仍保留] 参考路径未达到85分目标；完成运行不代表校准达标。", flush=True)
    except BaseException as error:
        if state.get("status") != "calibration_warning":
            state["status"] = "stopped"
        state["error"] = redact(str(error))
        raise
    finally:
        state["updated"] = now()
        write(output / "status.json", state)


def redact(value):
    for k in ("PACKY_API_KEY", "ARK_API_KEY", "LEGAL_BENCHMARK_CODEX_API_KEY"):
        if os.environ.get(k):
            value = value.replace(os.environ[k], "[REDACTED]")
    return re.sub(r"(?i)Bearer\s+[^\s\"',}]+", "Bearer [REDACTED]", value)


def credentials():
    for provider in ("PACKY", "ARK"):
        if not os.environ.get(provider + "_API_KEY"):
            if not sys.stdin.isatty():
                raise LaunchError("需要交互终端隐藏输入 " + provider + " key。")
            key = getpass.getpass(provider + " API key（隐藏，仅进程环境）: ").strip()
            if not key:
                raise LaunchError(provider + " key 为空。")
            os.environ[provider + "_API_KEY"] = key
    os.environ.setdefault("PACKY_BASE_URL", "https://cf.api.fan/v1")
    os.environ.setdefault("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("prepare", "run", "status"))
    p.add_argument("--case", choices=("003",), default="003")
    p.add_argument("--foreground", action="store_true", help="在当前终端运行；默认后台运行")
    p.add_argument("--codex-executable", default=os.environ.get("CODEX_EXECUTABLE", "codex"))
    args = p.parse_args()
    try:
        if args.command == "prepare":
            prepare()
            return 0
        if args.command == "status":
            result = {"protocol": PROTOCOL, "cases": {c: read(ROOT / "launcher_runs" / CASE_NAMES[c] / "status.json", {"status": "not_started"}) for c in chosen(args.case)}}
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        verify()
        credentials()
        (ROOT / "launcher_runs").mkdir(exist_ok=True)
        if not args.foreground:
            log = ROOT / "pipeline.log"
            cmd = [sys.executable, "-u", str(ROOT / "runner_003_continue.py"), "run", "--case", args.case, "--foreground", "--codex-executable", args.codex_executable]
            with log.open("a") as stream:
                child = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                                         start_new_session=True, env=os.environ.copy())
            print(f"[后台已提交] PID={child.pid}；日志：{log}\n查看：tail -f '{log}'\n后台取得运行锁后开始；请查看日志确认。")
            return 0
        with (ROOT / "launcher_runs/pipeline.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise LaunchError("已有启动器运行；没有重复开庭。")
            write(ROOT / "launcher_runs/process.json", {"pid": os.getpid(), "started": now(), "case": args.case, "status": "running"})
            try:
                for case in chosen(args.case):
                    run_case(case, args)
            finally:
                write(ROOT / "launcher_runs/process.json", {"pid": os.getpid(), "finished": now(), "status": "exited"})
        return 0
    except BaseException as error:
        print("[停止]", redact(str(error)), flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
