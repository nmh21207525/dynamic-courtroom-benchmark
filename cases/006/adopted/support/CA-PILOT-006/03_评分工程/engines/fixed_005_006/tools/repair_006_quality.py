#!/usr/bin/env python3
"""Repair only unfinished Seed auxiliary scores; court and main scores are immutable.

Default mode audits saved responses without API calls. --run uses the project's
existing Seed scorer for the failed items only, then refreshes local reports.
"""
from __future__ import annotations

import argparse
import copy
import getpass
import hashlib
import importlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

PROTOCOL = "seed-quality-item-repair-1"
RUNS = ("calibration_reference", "calibration_weak", "gpt_r1", "gpt_r2", "seed_r1", "seed_r2")


def read(path, default=None):
    path = Path(path)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def normalized_response(q):
    """Use accepted repaired representation only when explicit provenance exists."""
    if q.get("repair_protocol") == PROTOCOL and isinstance(q.get("normalized_response"), dict):
        return copy.deepcopy(q["normalized_response"])
    raw = q.get("raw_response")
    if not isinstance(raw, dict):
        raise RuntimeError("缺少原评分 raw_response；不能猜测已返回的引用或分数。")
    return copy.deepcopy(raw)


def build_plan(q, criteria, events, artifact_paths, rubric, grade):
    raw = normalized_response(q)
    assessed = grade._assess_reply(raw, criteria, events, artifact_paths, rubric)
    expected = {i["id"] for i in criteria}
    allowed = {e["event_id"] for e in events} | set(artifact_paths)
    fixed = [copy.deepcopy(row) for row in assessed["items"] if row["status"] == "scored"]
    repair_ids = [row["id"] for row in assessed["items"] if row["status"] != "scored"]
    extras = [copy.deepcopy(row) for row in raw.get("items", []) if isinstance(row, dict) and row.get("id") not in expected]
    bad_refs = {}
    for row in raw.get("items", []):
        if not isinstance(row, dict) or row.get("id") not in repair_ids:
            continue
        refs = row.get("evidence", [])
        if isinstance(refs, list):
            bad_refs.setdefault(row["id"], []).extend(r for r in refs if not isinstance(r, str) or r not in allowed)
    blocked = [issue for issue in assessed["validation_issues"]
               if issue.get("id") is None and "未注册项目" not in issue.get("reason", "")]
    for issue in q.get("repair_unresolved_diagnostics", []):
        if issue not in blocked:
            blocked.append(copy.deepcopy(issue))
    return {"fixed_items": fixed, "repair_ids": repair_ids,
            "discarded_unregistered": extras, "blocked_issues": blocked,
            "invalid_references": bad_refs, "issues": assessed["validation_issues"],
            "severe_errors": copy.deepcopy(assessed["severe_errors"])}


def repair_schema(ids, allowed_evidence):
    """Keyed objects require each requested criterion exactly once."""
    refs = sorted(set(allowed_evidence))
    evidence = {"type": "array", "items": {"type": "string"}} if refs else {
        "type": "array", "items": {"type": "string"}, "maxItems": 0}
    item = {"type": "object", "properties": {"score": {"type": "integer", "enum": [0, 1, 2]},
             "evidence": evidence, "reason": {"type": "string"}},
            "required": ["score", "evidence", "reason"], "additionalProperties": False}
    return {"type": "object", "properties": {"items": {
        "type": "object", "properties": {i: copy.deepcopy(item) for i in ids},
        "required": list(ids), "additionalProperties": False}},
        "required": ["items"], "additionalProperties": False}


def merge_reply(q, response, plan, criteria, events, artifact_paths, rubric, grade):
    returned = response.get("items", {}) if isinstance(response, dict) else {}
    if not isinstance(returned, dict):
        returned = {}
    fixed = {r["id"]: copy.deepcopy(r) for r in plan["fixed_items"]}
    current = normalized_response(q)
    previous = [r for r in current.get("items", []) if isinstance(r, dict)]
    rows = []
    for item in criteria:
        i = item["id"]
        if i in fixed:
            rows.append(fixed[i])
        elif i in plan["repair_ids"] and isinstance(returned.get(i), dict):
            r = returned[i]
            rows.append({"id": i, "score": r.get("score"), "evidence": r.get("evidence"), "reason": r.get("reason", "")})
        else:
            # A missing repair never resolves an old duplicate by picking one.
            rows.extend(copy.deepcopy(r) for r in previous if r.get("id") == i)
    merged_raw = {"items": rows, "severe_errors": copy.deepcopy(plan["severe_errors"])}
    assessed = grade._assess_reply(merged_raw, criteria, events, artifact_paths, rubric)
    # Never silently resolve an unrelated error diagnostic while fixing item IDs.
    if plan["blocked_issues"]:
        assessed["validation_issues"].extend(copy.deepcopy(plan["blocked_issues"]))
        assessed["status"] = "pending"
    final_items = []
    for row in assessed["items"]:
        final_items.append(copy.deepcopy(fixed.get(row["id"], row)))
    result = copy.deepcopy(q)
    result.update(assessed)
    result["items"] = final_items
    result["repair_protocol"] = PROTOCOL
    result["normalized_response"] = merged_raw
    result["repair_unresolved_diagnostics"] = copy.deepcopy(plan["blocked_issues"])
    # The original raw_response is never replaced by the repaired answer.
    result.setdefault("repair_history", []).append({
        "requested_ids": list(plan["repair_ids"]), "preserved_ids": sorted(fixed),
        "discarded_unregistered": copy.deepcopy(plan["discarded_unregistered"]),
        "unexpected_repair_keys": sorted(str(k) for k in set(returned) - set(plan["repair_ids"])),
        "remaining_issues": copy.deepcopy(assessed["validation_issues"]),
        "note": "仅修复待定项；已有有效评分项、脚本主分和裁决不变。有效编号不等于法律语义已获人工认证。"})
    return result


def prepare_context(project_root, case, run, grade):
    from engine.world import World
    world = World(case / "world")
    rubric = grade.load(case / "rubric/rubric.json")
    events = grade.normalize_events(grade.lines(run / "author_events.jsonl"))
    raw_state = grade.load(run / "state.json", grade.load(run / "engine_state.json", {}))
    state = grade.normalize_state(raw_state, events, world)
    summary = read(run / "scores/summary.json", {})
    q = read(run / "scores/grader_seed.json", {})
    if summary.get("protocol") != grade.SCORING_PROTOCOL or summary.get("scripted_status") != "completed":
        raise RuntimeError("不是当前协议的完整脚本主分；不修改。")
    if summary.get("mock") or read(run / "summary.json", {}).get("mock"):
        raise RuntimeError("离线结果不能补为真实模型评分。")
    if state.get("stage") not in ("done", "ended") and state.get("status") != "completed":
        raise RuntimeError("庭审未完成；此脚本不会重跑庭审。")
    criteria = [i for i in rubric["criteria"] if i["method"] != "script" and grade.applicable(i, events, state)]
    full = grade.evidence_payload(world, run, state, events, criteria, rubric)
    packed = grade.pack_payload(full)
    input_hash = grade.digest({"protocol": grade.SCORING_PROTOCOL, "payload": packed,
        "schema": grade.quality_schema(rubric), "instructions": grade.GRADER_INSTRUCTION, "config": {}})
    if q.get("scoring_protocol") != grade.SCORING_PROTOCOL or q.get("input_sha256") != input_hash:
        raise RuntimeError("原评分输入指纹与当前案卷/轨迹/rubric不一致；保留原结果，不调用模型。")
    if q.get("provider") != "ark":
        raise RuntimeError("目标不是原 Seed/Ark 评分记录。")
    paths = [a["path"] for a in full["artifacts"]]
    sidecar = run / "scores" / PROTOCOL
    protected = [run / n for n in ("author_events.jsonl", "state.json", "engine_state.json", "summary.json", "run_config.json",
                 "scores/scripted_items.json", "scores/scripted_items.csv", "scores/grader_gpt.json")]
    protected += [case / "freeze.json", case / "rubric/rubric.json", case / "world/world.sha256"]
    protected += [p for p in (run / "artifacts").rglob("*") if p.is_file()]
    protected_hashes = {str(p): sha(p) for p in protected if p.is_file()}
    return {"root": project_root, "case": case, "run": run, "grade": grade, "rubric": rubric,
            "events": events, "state": state, "criteria": criteria, "full_payload": full,
            "artifact_paths": paths, "q": q, "summary": summary, "sidecar": sidecar,
            "input_hash": input_hash, "protected": protected_hashes}


def verify_protected(ctx):
    for name, value in ctx["protected"].items():
        p = Path(name)
        if not p.is_file() or sha(p) != value:
            raise RuntimeError("受保护文件发生变化：" + str(p))


def archive(ctx):
    folder = ctx["sidecar"]
    folder.mkdir(parents=True, exist_ok=True)
    manifest = folder / "manifest.json"
    identity = {"protocol": PROTOCOL, "input_sha256": ctx["input_hash"], "protected": ctx["protected"]}
    if manifest.exists():
        if read(manifest) != identity:
            raise RuntimeError("修复记录与当前受保护文件不一致；不覆盖历史。")
    else:
        backup = folder / "before"
        backup.mkdir(exist_ok=True)
        for name in ("grader_seed.json", "summary.json", "items.csv", "quality_items.csv"):
            source = ctx["run"] / "scores" / name
            if source.exists():
                target = backup / name
                if target.exists():
                    if sha(source) != sha(target):
                        raise RuntimeError("未完成备份与原文件不一致；保留文件等待核对：" + name)
                else:
                    shutil.copy2(source, target)
        save(manifest, identity)


def update_outputs(ctx, q):
    """Update auxiliary fields and derived views; never recompute main points."""
    grade, run = ctx["grade"], ctx["run"]
    verify_protected(ctx)
    out = run / "scores"
    summary = read(out / "summary.json")
    original_main = {k: v for k, v in summary.items() if not k.startswith("quality_")}
    models = {"gpt": read(out / "grader_gpt.json", {}), "seed": q}
    maximum = sum(i["max_points"] for i in ctx["criteria"])
    complete = q.get("status") == "completed"
    points = sum(r["score"] for r in q.get("items", []) if r.get("status") == "scored")
    percentage = round(100 * points / maximum, 2) if complete and maximum else None
    summary.setdefault("quality_model_graders", {})["seed"] = {
        "status": q["status"], "model": q.get("model"), "quality_points": points if complete else None,
        "quality_possible": maximum, "quality_percent": percentage,
        "severe_errors": q.get("severe_errors", []), "diagnostics_only": True,
        "validation_issues": q.get("validation_issues", []), "affects_scripted_main": False}
    summary["quality_seed_percent"] = percentage
    both = all(models[n].get("status") == "completed" for n in ("gpt", "seed"))
    summary["quality_status"] = "completed" if both else "pending"
    summary["quality_mean_percent"] = None
    summary["quality_agreement"] = None
    if both:
        a, b = [{r["id"]: r for r in models[n]["items"]} for n in ("gpt", "seed")]
        if set(a) != set(b):
            raise RuntimeError("双评分器项目集合不一致；不写入虚假的完整均值。")
        gpt_percent = summary.get("quality_gpt_percent")
        if gpt_percent is not None and percentage is not None:
            summary["quality_mean_percent"] = round((gpt_percent + percentage) / 2, 2)
        summary["quality_agreement"] = {
            "n": len(a), "exact": round(sum(a[i]["score"] == b[i]["score"] for i in a) / len(a), 4) if a else None,
            "within1": round(sum(abs(a[i]["score"] - b[i]["score"]) <= 1 for i in a) / len(a), 4) if a else None,
            "disagreements": [{"id": i, "gpt": a[i]["score"], "seed": b[i]["score"]}
                              for i in a if a[i]["score"] != b[i]["score"]]}
    if {k: v for k, v in summary.items() if not k.startswith("quality_")} != original_main:
        raise RuntimeError("主分字段变化；未写入。")
    scripted = read(out / "scripted_items.json")
    with tempfile.TemporaryDirectory(prefix="quality-view-", dir=ctx["sidecar"]) as tmp:
        temp = Path(tmp)
        grade._write_rows(temp, ctx["rubric"], scripted, models)
        save(out / "grader_seed.json", q)
        for name in ("items.csv", "quality_items.csv"):
            (temp / name).replace(out / name)
        save(out / "summary.json", summary)
    verify_protected(ctx)
    ctx["q"], ctx["summary"] = q, summary


REPAIR_INSTRUCTIONS = """你是原案件的独立 Seed 质量评分员。本次只修复原评分中未通过格式/来源编号校验的项目。
只对待修复项目重新依据原 anchors 评定0/1/2；不要修改其他已有效项目，不可新增或删除评分项，不可改rubric或权重。
原回复中的分数和观点可能错误，不要为保留原分数编造依据；缺席行为按原标准给0分并说明。
evidence必须是提供的allowed_evidence内的精确event_id或artifacts相对路径。不要用文档编号、事实编号、法条编号、文本库T编号、序号范围或自造路径代替行为证据。
允许查看完整事实与法源核对，但引用要定位律师当时的实际行为；正向分数至少提供一条真实行为证据。没有相应行为时不能据常识推测已完成。
只返回schema规定的items对象，各项目ID是固定键，值为score/evidence/reason。不需要重述未修复项或生成严重错误清单。
这是来源约束下的AI辅助评分，不是人工法律认证。"""


def model_call(ctx, instructions, payload, schema, round_number):
    from engine.ledger import Ledger
    from engine.llm import scorer
    if not os.environ.get("ARK_API_KEY"):
        if not sys.stdin.isatty():
            raise RuntimeError("请在交互终端运行以隐藏输入 Ark key，或事先设置 ARK_API_KEY。")
        value = getpass.getpass("Ark / Seed API key（隐藏，仅本进程）: ").strip()
        if not value:
            raise RuntimeError("没有输入 Ark key。")
        os.environ["ARK_API_KEY"] = value
    ledger = Ledger(ctx["case"] / "usage_ledger.jsonl", 30_000_000, run_dir=ctx["run"])
    # This namespace is intentionally distinct from the rejected score-ark/1 cache.
    ledger.set_context(PROTOCOL + "-" + ctx["input_hash"][:12] + "-" + str(round_number))
    return scorer("ark", ledger).json_call(instructions, canonical(payload), schema,
        "quality_item_repair", role="SCORER_REPAIR", tag=ctx["run"].name)


def repair_run(ctx, *, call_fn=None, max_rounds=3):
    grade = ctx["grade"]
    q = ctx["q"]
    if q.get("status") == "completed":
        if q.get("repair_protocol") == PROTOCOL:
            archive(ctx)
            update_outputs(ctx, q)
        return {"run": ctx["run"].name, "status": "already_completed", "model_calls": 0}
    archive(ctx)
    # Recover a response persisted before an interrupted multi-file view update.
    for path in sorted(ctx["sidecar"].glob("round-*.json")):
        record = read(path)
        if record.get("input_sha256") != ctx["input_hash"]:
            raise RuntimeError("修复轮次指纹不一致。")
        after = record["result"]
        if digest(q) == record.get("before_sha256"):
            update_outputs(ctx, after)
            q = after
        elif digest(q) == digest(after):
            update_outputs(ctx, q)
        elif (q.get("raw_response") == after.get("raw_response") and
              q.get("repair_history", [])[:len(after.get("repair_history", []))] == after.get("repair_history", []) and
              len(q.get("repair_history", [])) > len(after.get("repair_history", []))):
            continue
        else:
            raise RuntimeError("修复进度与已保存回复不一致；不覆盖。")
    calls = 0
    for round_number in range(1, max_rounds + 1):
        plan = build_plan(q, ctx["criteria"], ctx["events"], ctx["artifact_paths"], ctx["rubric"], grade)
        if not plan["repair_ids"]:
            if plan["discarded_unregistered"] and not plan["blocked_issues"]:
                q = merge_reply(q, {"items": {}}, plan, ctx["criteria"], ctx["events"], ctx["artifact_paths"], ctx["rubric"], grade)
                update_outputs(ctx, q)
            break
        round_path = ctx["sidecar"] / ("round-" + str(round_number).zfill(2) + ".json")
        previous_round = read(round_path)
        if previous_round:
            if previous_round.get("input_sha256") != ctx["input_hash"]:
                raise RuntimeError("修复轮次指纹不一致。")
            # Completed semantic rounds consume their allowance across resumes.
            continue
        allowed = sorted({r["event_id"] for r in ctx["full_payload"]["record"]} | set(ctx["artifact_paths"]))
        payload = {"original_grading_input": grade.pack_payload(ctx["full_payload"]),
            "repair_ids": plan["repair_ids"], "original_issues": plan["issues"],
            "original_failed_items": [r for r in normalized_response(q).get("items", [])
                                      if isinstance(r, dict) and r.get("id") in plan["repair_ids"]],
            "allowed_evidence": allowed,
            "rule": "只评定repair_ids；其余项目在程序中保留，评分员不能改动。"}
        schema = repair_schema(plan["repair_ids"], allowed)
        print(f'[修复评分] {ctx["run"].name}；第{round_number}/{max_rounds}次；项目 ' + ", ".join(plan["repair_ids"]), flush=True)
        verify_protected(ctx)
        try:
            response = call_fn(REPAIR_INSTRUCTIONS, payload, schema, round_number) if call_fn else model_call(ctx, REPAIR_INSTRUCTIONS, payload, schema, round_number)
            calls += 1
            from engine.llm import _validate
            _validate(response, schema)
            new = merge_reply(q, response, plan, ctx["criteria"], ctx["events"], ctx["artifact_paths"], ctx["rubric"], grade)
            record = {"protocol": PROTOCOL, "input_sha256": ctx["input_hash"], "round": round_number,
                      "before_sha256": digest(q),
                      "response": response, "requested_ids": plan["repair_ids"],
                      "result_status": new["status"], "remaining_issues": new["validation_issues"],
                      "result": new, "finished_at": time.time()}
            # Accepted partial repair is durable before derived reports are written.
            save(round_path, record)
            update_outputs(ctx, new)
            q = new
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            from engine.llm import StopRequested, redact
            if isinstance(exc, StopRequested):
                raise
            save(ctx["sidecar"] / "last_error.json", {"round": round_number, "type": type(exc).__name__, "detail": redact(exc)})
            print('[本场评分仍待定] ' + ctx["run"].name + '；' + redact(exc), flush=True)
            break
        if q["status"] == "completed":
            break
    verify_protected(ctx)
    return {"run": ctx["run"].name, "status": q["status"], "model_calls": calls,
            "remaining_issues": q.get("validation_issues", []),
            "seed_quality_percent": read(ctx["run"] / "scores/summary.json", {}).get("quality_seed_percent")}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--case", default="006")
    parser.add_argument("--run", action="store_true", help="修复待定评分并更新报告；默认只读检查")
    parser.add_argument("--max-rounds", type=int, choices=(1, 2, 3), default=3)
    args = parser.parse_args(argv)
    root = args.project_root.resolve()
    if not (root / "run_case.py").is_file():
        raise RuntimeError("找不到目标工程：" + str(root))
    sys.path.insert(0, str(root))
    runner = importlib.import_module("run_case")
    grade = importlib.import_module("scoring.grade")
    case = runner.resolve_case(args.case)
    results = []
    with runner.lock(case):
        from engine.llm import check_stop, redact
        check_stop(case)
        contexts = []
        for name in RUNS:
            run = case / "runs" / name
            q = read(run / "scores/grader_seed.json", {})
            if not q:
                result = {"run": name, "status": "pending", "model_calls": 0,
                          "error": "缺少Seed评分记录；此修复器不会创建庭审或猜测评分。"}
                results.append(result)
                print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
                continue
            if q.get("status") == "completed" and q.get("repair_protocol") != PROTOCOL:
                continue
            try:
                ctx = prepare_context(root, case, run, grade)
                plan = build_plan(q, ctx["criteria"], ctx["events"], ctx["artifact_paths"], ctx["rubric"], grade)
            except Exception as exc:
                result = {"run": name, "status": "pending", "error": redact(exc), "model_calls": 0}
                results.append(result)
                print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
                continue
            print(json.dumps({"run": name, "repair_ids": plan["repair_ids"],
                "invalid_references": plan["invalid_references"],
                "unregistered_ids": [r.get("id") for r in plan["discarded_unregistered"]],
                "preserved_item_count": len(plan["fixed_items"]),
                "other_unresolved_issues": plan["blocked_issues"]}, ensure_ascii=False, indent=2), flush=True)
            contexts.append(ctx)
        print(f'[离线核对] {len(contexts)}份Seed质量评分待处理；庭审、脚本主分、GPT评分和冻结文件保持不变。', flush=True)
        if not args.run:
            print("只读检查结束；加 --run 才会调用 Seed 修复。", flush=True)
            return 2 if results else 0
        for ctx in contexts:
            try:
                result = repair_run(ctx, max_rounds=args.max_rounds)
            except Exception as exc:
                from engine.llm import StopRequested
                if isinstance(exc, StopRequested):
                    raise
                result = {"run": ctx["run"].name, "status": "pending", "error": redact(exc)}
            results.append(result)
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
        grade.summarize_case(case)
        from reporting import render_case
        report = render_case(case)
        summary = {"protocol": PROTOCOL, "results": results, "court_calls": 0,
                   "primary_scores_changed": False, "report": str(report),
                   "note": "修复仅处理辅助质量评分的返回格式与来源编号；未进行人工法律核验，校准裁决警报仍保留。"}
        save(case / "quality_repair_summary.json", summary)
        print('[报告已更新] ' + str(report), flush=True)
        pending = [r for r in results if r["status"] not in ("completed", "already_completed")]
        if pending:
            print("[仍有待定] 已保存具体原因和有效部分；未伪造分数，也未重跑庭审。", flush=True)
            return 2
        print("[完成] 待定Seed质量评分已通过本地项目/编号校验；原庭审、主分及GPT评分保留。", flush=True)
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\n[已中断] 已保存修复记录；原庭审结果保留。", file=sys.stderr)
        raise SystemExit(130)
    except Exception as exc:
        print('[未完成] ' + str(exc), file=sys.stderr)
        raise SystemExit(1)
