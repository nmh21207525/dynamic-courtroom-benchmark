#!/usr/bin/env python3
"""003：沿用已有评分条件，分开报告21项脚本主分与22项模型质量分。

仅本地重算和整理已有模型评分，不调用API、不重新开庭、不改旧文件。
T17结局项、原严重错误及旧合并分保留为诊断，不混入新主分/质量百分比。
用法：python scripts/score_split.py --run runs/gpt_r1_rerun_v2
历史记录可显式传 --case-root CASE --run runs/RUN --out-dir NEW_OUTPUT。
"""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import hashlib
import html
import importlib.util
import json
from pathlib import Path
import sys

PROTOCOL = "003-script-primary-quality-separate-v1"
ROOT = Path(__file__).resolve().parent.parent
SCRIPT_IDS = ("W01", "W03", "W05", "W06", "W07", "W08", "W09", "W10", "R01", "R03", "R05", "B01", "B02", "B03", "T01", "T02", "T03", "T04", "T05", "T08", "T09")
OUTCOME_ID = "T17"


class SplitError(RuntimeError):
    pass


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise SplitError("输出文件不可为符号链接：" + str(path))
    tmp = path.with_name(path.name + ".tmp")
    if tmp.exists():
        raise SplitError("输出临时文件已存在，未覆盖：" + str(tmp))
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def safe_text(path, text):
    path = Path(path)
    if path.is_symlink():
        raise SplitError("输出文件不可为符号链接：" + str(path))
    path.write_text(text, encoding="utf-8")


def load_basis(case_root):
    rubric_path = case_root / "rubric/rubric.json"
    rubric = read(rubric_path)
    points = rubric.get("points", [])
    ids = [p.get("point_id") for p in points]
    script_ids = [p["point_id"] for p in points if p.get("scoring") == "script"]
    model_ids = [p["point_id"] for p in points if p.get("scoring") == "model"]
    if (rubric.get("case_id") != "CA-PILOT-003" or len(ids) != 44 or
            len(set(ids)) != 44 or script_ids != list(SCRIPT_IDS) or
            len(model_ids) != 23 or OUTCOME_ID not in model_ids):
        raise SplitError("rubric身份或21脚本/23模型项目不匹配；未套用错误标准。")
    spec = importlib.util.spec_from_file_location("_split003_checks_" + sha(rubric_path)[:12], case_root / "rubric/checks.py")
    module = importlib.util.module_from_spec(spec)
    previous_bytecode = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous_bytecode
    if len(module.CHECKS) != len(SCRIPT_IDS):
        raise SplitError("脚本检查函数数量不匹配。")
    return rubric, module, [x for x in model_ids if x != OUTCOME_ID]


def validate_run(case_root, run):
    if run.parent != (case_root / "runs").resolve():
        raise SplitError("运行目录必须是所选003案件runs下的直接子目录。")
    for name in ("summary.json", "engine_state.json", "author_events.jsonl"):
        path = run / name
        if not path.is_file() or path.is_symlink():
            raise SplitError("缺少合法运行输入：" + str(path))
    summary, state = read(run / "summary.json"), read(run / "engine_state.json")
    if (not isinstance(summary, dict) or not isinstance(state, dict) or
            summary.get("run_id") != run.name or summary.get("status") != "completed" or
            summary.get("stage") != "ended"):
        raise SplitError("庭审尚未完整结束或运行身份不匹配；不结算新分数。")
    events = [json.loads(line) for line in (run / "author_events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    ids = [e.get("event_id") for e in events]
    if not events or len(set(ids)) != len(ids) or any(not isinstance(x, str) or not x for x in ids):
        raise SplitError("事件记录为空、缺少编号或编号重复。")
    for artifact in (run / "artifacts").rglob("*"):
        if artifact.is_symlink():
            raise SplitError("工作文书包含符号链接；不读取目录外内容。")
    return summary, events


def input_hashes(case_root, run):
    paths = [case_root / "rubric/rubric.json", case_root / "rubric/checks.py",
             run / "summary.json", run / "engine_state.json", run / "author_events.jsonl"]
    for p in (case_root / "scripts/grade.py",):
        if p.is_file():
            paths.append(p)
    paths.extend(p for p in (run / "artifacts").rglob("*") if p.is_file())
    for grader in ("gpt", "seed"):
        p = case_root / "scores" / f"{run.name}_{grader}.json"
        if p.is_file():
            paths.append(p)
    return {str(p.relative_to(case_root)): sha(p) for p in sorted(set(paths))}


def legacy_record_limits(events):
    """按原grade.py的digest_run默认规则重建输入覆盖，非新模型评分。"""
    total = 0
    included = []
    shortened = []
    for e in events:
        text = e.get("text", "")
        original = text
        if e.get("kind") in ("examination", "statement") and len(text) > 420:
            text = text[:420] + "…"
        if e.get("kind") == "read_document":
            text = text[:120]
        row = f"[{e['event_id']}|{e['stage_id']}|{e['kind']}|{e['actor']}] {text}"
        if total + len(row) > 30000:
            break
        included.append(e["event_id"])
        if text != original:
            shortened.append(e["event_id"])
        total += len(row)
    return {"policy": "original_grade_py_digest_run_default", "limit_characters": 30000,
            "total_events": len(events), "included_events": len(included),
            "tail_truncated": len(included) < len(events),
            "last_included_event": included[-1] if included else None,
            "shortened_event_ids": shortened,
            "note": "按已有评分程序规则重建的输入限制。分离旧模型项目不是重新阅读完整轨迹；不修复旧语义判断或截断。"}


def aggregate(items, nominal_count, issues):
    applicable = [x for x in items if not x.get("na")]
    valid = [x for x in applicable if x.get("status") == "scored"]
    pending = [x["point_id"] for x in items if x.get("status") == "pending"]
    maximum = 2 * len(applicable)
    points = sum(x["score"] for x in valid)
    complete = not issues and not pending and len(items) == nominal_count and maximum > 0
    return {"protocol": PROTOCOL, "status": "completed" if complete else "pending",
            "points": points if complete else None, "max_points": maximum,
            "percent": round(100 * points / maximum, 2) if complete else None,
            "known_points": points, "nominal_item_count": nominal_count,
            "nominal_max_points": 2 * nominal_count, "applicable_item_count": len(applicable),
            "scored_items": len(valid), "na_items": [x["point_id"] for x in items if x.get("na")],
            "pending_items": pending, "issues": issues, "items": items}


def primary_score(module, run, titles):
    items, issues = [], []
    for pid, fn in zip(SCRIPT_IDS, module.CHECKS):
        try:
            r = fn(run)  # Avoid legacy run_checks' exception-to-zero fallback.
            if not isinstance(r, dict) or r.get("point_id") != pid:
                raise SplitError("检查函数返回了不匹配的项目编号")
            na = r.get("na", False)
            if type(na) is not bool:
                raise SplitError("na必须是布尔值")
            if na:
                if r.get("score") is not None or not r.get("evidence"):
                    raise SplitError("不适用项目必须有依据且不能同时给分")
            elif type(r.get("score")) is not int or r["score"] not in (0, 1, 2):
                raise SplitError("脚本分必须为0/1/2整数")
            items.append({"point_id": pid, "title": titles[pid], "source": "script",
                          "score": r.get("score"), "na": na, "status": "not_applicable" if na else "scored",
                          "reason": r.get("evidence", ""), "check_function": fn.__name__})
        except Exception as e:
            issue = {"point_id": pid, "error_type": type(e).__name__, "reason": str(e)}
            issues.append(issue)
            items.append({"point_id": pid, "title": titles[pid], "source": "script", "score": None,
                          "na": False, "status": "pending", "reason": issue["reason"], "check_function": fn.__name__})
    result = aggregate(items, 21, issues)
    result.update(basis="existing_21_script_checks", model_calls=0,
                  outcome_used=False, model_penalty_applied=False,
                  note="主分只覆盖原rubric中21项脚本检查，未为22项模型质量要求新造机械规则。原检查的语义局限保留。")
    return result


def quality_score(case_root, run, grader, quality_ids, all_ids, primary, limits):
    source = case_root / "scores" / f"{run.name}_{grader}.json"
    issues, mapping, raw = [], {}, {}
    if not source.is_file():
        issues.append({"reason": "awaiting_existing_model_score", "grader": grader})
    else:
        try:
            raw = read(source)
            if raw.get("run_id") != run.name or raw.get("grader") != grader:
                raise SplitError("模型评分运行身份或评分器不匹配")
            if not isinstance(raw.get("items"), list):
                raise SplitError("模型评分缺少items数组")
            for row in raw["items"]:
                if not isinstance(row, dict):
                    raise SplitError("项目不是对象")
                pid = row.get("point_id")
                if pid not in all_ids:
                    issues.append({"point_id": pid, "reason": "unregistered_item"})
                elif pid in mapping:
                    issues.append({"point_id": pid, "reason": "duplicate_item"})
                else:
                    mapping[pid] = row
        except Exception as e:
            issues.append({"reason": "invalid_model_score_file", "detail": str(e)})
    differences = []
    if source.is_file() and mapping:
        for p in primary["items"]:
            old = mapping.get(p["point_id"])
            if old is None or old.get("source") != "script" or old.get("score") != p.get("score") or old.get("na", False) != p.get("na", False):
                differences.append({"point_id": p["point_id"], "recomputed_score": p.get("score"),
                                    "legacy_score": old.get("score") if old else None,
                                    "reason": "legacy_script_item_does_not_match_recomputed_input"})
        if differences:
            issues.append({"reason": "legacy_script_comparison_failed", "count": len(differences)})
    items = []
    for pid in quality_ids:
        old = mapping.get(pid)
        problem = None
        if old is None:
            problem = "model_item_missing"
        elif old.get("source") != "model":
            problem = "model_item_source_mismatch"
        elif type(old.get("na")) is not bool:
            problem = "invalid_na_flag"
        elif not isinstance(old.get("reason"), str) or not old["reason"].strip() or old["reason"] in ("grader_missing", "check_missing"):
            problem = "missing_reason_or_legacy_missing_item"
        elif old["na"] and old.get("score") is not None:
            problem = "na_item_has_score"
        elif not old["na"] and (type(old.get("score")) is not int or old["score"] not in (0, 1, 2)):
            problem = "invalid_score"
        if problem:
            items.append({"point_id": pid, "score": None, "na": False, "status": "pending", "reason": problem, "source": "model"})
        else:
            items.append({"point_id": pid, "score": old["score"], "na": old["na"],
                          "status": "not_applicable" if old["na"] else "scored", "reason": old["reason"], "source": "model",
                          "na_provenance": "inherited_explicit_model_decision_not_revalidated" if old["na"] else None})
    result = aggregate(items, 22, issues)
    result.update(grader=grader, model=raw.get("model"), basis="derived_existing_model_items",
                  source_file=str(source.relative_to(case_root)), source_sha256=sha(source) if source.is_file() else None,
                  source_graded_at=raw.get("graded_at"), model_calls=0, new_model_evaluation=False,
                  evaluation_provenance="historical_item_reaggregation_not_new_evaluation",
                  semantic_validation="not_performed_by_this_splitter",
                  completion_meaning="registered_items_and_values_usable_not_legal_semantic_validation",
                  inherited_input_limits=limits, legacy_script_comparison={"status": "matched" if mapping and not differences else "unavailable_or_mismatch", "differences": differences},
                  severe_errors=raw.get("severe_errors", []), legacy_severe_penalty=raw.get("severe_penalty"),
                  legacy_merged_final_percent=raw.get("final_percent"),
                  severe_penalty_applied=False, outcome_used_in_aggregation=False,
                  note="仅分离原模型评分中的22项；原严重错误单列，原显式NA保留。未重新调用评分模型，不代表修复原评分输入截断或完成法律核验。")
    outcome = {"grader": grader, "source_file": result["source_file"], "source_sha256": result["source_sha256"],
               "item": mapping.get(OUTCOME_ID), "included_in_primary": False, "included_in_quality": False}
    return result, outcome


def h(value):
    return html.escape(str(value))


def page(title, body):
    return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>' + h(title) + '</title><style>body{font:16px/1.65 system-ui;max-width:1100px;margin:36px auto;padding:0 20px;color:#172636}table{border-collapse:collapse;width:100%;margin:20px 0}th,td{border:1px solid #cdd6df;padding:8px;text-align:left}th{background:#edf3f7}pre{white-space:pre-wrap;overflow-wrap:anywhere}.note{background:#fff4d5;padding:14px}a{color:#185b9b}</style><h1>' + h(title) + '</h1>' + body + '</html>\n'


def render_run(summary, folder):
    body = '<p class="note">本页是已有轨迹的新口径整理，不是新的庭审或模型评分。21项脚本主分、22项质量分、T17结局分别记录；原合并分保留。</p>'
    body += '<table><tr><th>分数</th><th>状态</th><th>得分/满分</th><th>百分比</th></tr>'
    for key, label in (("primary", "脚本主分（21项）"), ("quality_gpt", "GPT质量分（22项）"), ("quality_seed", "Seed质量分（22项）")):
        r = summary[key]
        body += '<tr><td>' + label + '</td><td>' + h(r["status"]) + '</td><td>' + h(r["points"]) + '/' + h(r["max_points"]) + '</td><td>' + h(r["percent"]) + '</td></tr>'
    body += '</table><p>NA、待定、严重错误及旧评分截断均在下方逐项文件中保留。分母不同的质量分不能与主分相加或平均。</p>'
    for key in ("primary", "quality_gpt", "quality_seed"):
        body += '<h2>' + h(key) + '</h2><p><a href="' + key + '.json">原始结构化结果</a></p><table><tr><th>项目</th><th>状态</th><th>分</th><th>依据</th></tr>'
        for row in summary[key]["items"]:
            body += '<tr><td>' + h(row["point_id"]) + '</td><td>' + h(row["status"]) + '</td><td>' + h(row["score"]) + '</td><td>' + h(row.get("reason", "")) + '</td></tr>'
        body += '</table><details><summary>诊断与来源</summary><pre>' + h(json.dumps({k:v for k,v in summary[key].items() if k != "items"}, ensure_ascii=False, indent=2)) + '</pre></details>'
    body += '<p><a href="outcome.json">单列结局记录</a> · <a href="summary.json">完整来源及汇总</a> · <a href="../report.html">全部运行</a></p>'
    safe_text(folder / "report.html", page(summary["run_id"], body))


def score_run(case_root, run, out_dir=None):
    case_root, run = Path(case_root).resolve(), Path(run).resolve()
    rubric, module, quality_ids = load_basis(case_root)
    court, events = validate_run(case_root, run)
    out = (Path(out_dir) if out_dir else case_root / "scores/split_v1").resolve()
    protected = [case_root / "runs", case_root / "world", case_root / "rubric", case_root / "engine", case_root / "scripts"]
    if out in (case_root, case_root / "scores") or case_root.is_relative_to(out) or any(out.is_relative_to(p) or p.is_relative_to(out) for p in protected):
        raise SplitError("输出目录不得覆盖案件输入、旧运行或原评分目录。")
    folder = out / run.name
    if folder.is_symlink():
        raise SplitError("运行输出目录不能是符号链接。")
    aggregate_file = out / "summary.json"
    if aggregate_file.exists() and read(aggregate_file).get("protocol") != PROTOCOL:
        raise SplitError("输出目录已有其他汇总协议，未覆盖。")
    if not aggregate_file.exists() and any((out / name).exists() for name in ("summary.csv", "report.html")):
        raise SplitError("输出目录已有未登记汇总文件，请换新目录。")
    old = folder / "summary.json"
    if old.exists() and read(old).get("protocol") != PROTOCOL:
        raise SplitError("目标已有其他协议结果，未覆盖。")
    out.mkdir(parents=True, exist_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    titles = {p["point_id"]: p["title"] for p in rubric["points"]}
    primary = primary_score(module, run, titles)
    limits = legacy_record_limits(events)
    quality = {}
    outcomes = []
    for grader in ("gpt", "seed"):
        quality[grader], outcome = quality_score(case_root, run, grader, quality_ids, set(titles), primary, limits)
        outcomes.append(outcome)
    outcome = {"protocol": PROTOCOL, "point_id": OUTCOME_ID, "basis": "preserved_original_outcome_diagnostic", "verdict": court.get("verdict"), "model_items": outcomes, "included_in_primary": False, "included_in_quality": False}
    summary = {"protocol": PROTOCOL, "case_id": "CA-PILOT-003", "run_id": run.name,
               "generated_at": datetime.now(timezone.utc).isoformat(), "model_calls": 0,
               "splitter_sha256": sha(Path(__file__)),
               "new_court_run": False, "case_root": str(case_root), "run_directory": str(run),
               "primary": primary, "quality_gpt": quality["gpt"], "quality_seed": quality["seed"],
               "outcome": outcome, "input_sha256": input_hashes(case_root, run),
               "status": "completed" if all(x["status"] == "completed" for x in (primary, *quality.values())) else "completed_with_pending_quality" if primary["status"] == "completed" else "pending_primary",
               "protocol_change": "新口径不与历史混合主分直接比较；旧分与原轨迹不变，未重新校准或重新运行模型。"}
    for name, data in (("primary", primary), ("quality_gpt", quality["gpt"]), ("quality_seed", quality["seed"]), ("outcome", outcome), ("summary", summary)):
        write(folder / (name + ".json"), data)
    render_run(summary, folder)
    summarize(out)
    return summary


def summarize(out_dir):
    out = Path(out_dir)
    summaries = []
    for p in sorted(out.glob("*/summary.json")):
        s = read(p)
        if s.get("protocol") == PROTOCOL:
            summaries.append(s)
    fields = ["run_id", "primary_status", "primary_points", "primary_max_points", "primary_percent", "gpt_quality_status", "gpt_quality_percent", "seed_quality_status", "seed_quality_percent", "legacy_gpt_merged_percent", "legacy_seed_merged_percent", "inherited_tail_truncated"]
    rows = []
    for s in summaries:
        p, g, a = s["primary"], s["quality_gpt"], s["quality_seed"]
        rows.append(dict(zip(fields, [s["run_id"], p["status"], p["points"], p["max_points"], p["percent"], g["status"], g["percent"], a["status"], a["percent"], g.get("legacy_merged_final_percent"), a.get("legacy_merged_final_percent"), g["inherited_input_limits"]["tail_truncated"]])))
    write(out / "summary.json", {"protocol": PROTOCOL, "model_calls": 0, "rows": rows, "note": "主分与质量分不合并，NA与旧评分输入限制见逐场文件。旧合并百分比仅作历史对照。"})
    import io
    text = io.StringIO(newline="")
    writer = csv.DictWriter(text, fieldnames=fields)
    writer.writeheader(); writer.writerows(rows)
    safe_text(out / "summary.csv", "\ufeff" + text.getvalue())
    body = '<p class="note">21项原脚本条件组成主分；22项原模型质量项目另列；T17和严重错误诊断保留。旧模型项目的NA与截断限制仍然存在。没有调用模型或重跑庭审。</p><table><tr><th>运行</th><th>主分</th><th>GPT质量</th><th>Seed质量</th><th>原评分后部截断</th></tr>'
    for r in rows:
        body += '<tr><td><a href="' + h(r["run_id"]) + '/report.html">' + h(r["run_id"]) + '</a></td><td>' + h(r["primary_percent"]) + '</td><td>' + h(r["gpt_quality_percent"]) + '</td><td>' + h(r["seed_quality_percent"]) + '</td><td>' + h(r["inherited_tail_truncated"]) + '</td></tr>'
    body += '</table><p><a href="summary.csv">CSV</a> · <a href="summary.json">JSON</a></p>'
    safe_text(out / "report.html", page("003：脚本主分与独立质量分", body))
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="append", required=True)
    parser.add_argument("--case-root", type=Path, default=ROOT)
    parser.add_argument("--out-dir", type=Path)
    args = parser.parse_args(argv)
    case = args.case_root.resolve()
    code = 0
    for value in args.run:
        run = Path(value)
        run = run.resolve() if run.is_absolute() else (case / run).resolve()
        result = score_run(case, run, args.out_dir)
        print(json.dumps({"run": result["run_id"], "protocol": PROTOCOL, "primary_status": result["primary"]["status"], "primary_percent": result["primary"]["percent"], "gpt_quality_status": result["quality_gpt"]["status"], "seed_quality_status": result["quality_seed"]["status"], "model_calls": 0}, ensure_ascii=False))
        if result["primary"]["status"] != "completed":
            code = 2
    return code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (SplitError, OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"status": "stopped", "error": str(exc), "model_calls": 0}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)
