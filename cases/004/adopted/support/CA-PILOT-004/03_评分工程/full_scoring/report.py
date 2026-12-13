"""Offline reports for the same full rubric scored by scripts, GPT and Seed.

Reporting never calls a model or changes the frozen opportunity set. Incomplete
ratings retain the full applicable denominator and have no overall percentage.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
import html
import hashlib
import json
import math
from pathlib import Path
from typing import Any

DEFAULT_PROTOCOL = "full-rubric-triple-v1"
COMPLETE = {"completed", "complete", "scored"}
LABELS = {"script": "脚本主分", "gpt": "GPT全量评分", "seed": "Seed全量评分"}
OUTCOME_IDS = {"003": {"T17"}, "004": {"X01", "X02"}, "005": {"O01"}, "006": {"O01"}}

STYLE = """
:root{color-scheme:light;font-family:system-ui,-apple-system,'Segoe UI',sans-serif;color:#182631;background:#f3f6f9}
body{margin:0;padding:28px}main{max-width:1400px;margin:auto}h1{font-size:27px;margin:0 0 10px}h2{font-size:19px;margin-top:26px}
p,li{line-height:1.65}.sub{color:#536879}.notice{background:#fff4d9;border-left:4px solid #b77916;padding:12px 16px;margin:14px 0}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.card{background:white;border:1px solid #dce4ec;border-radius:8px;padding:16px}.value{font-size:28px;font-weight:700;margin:8px 0}
.scroll{overflow:auto;background:white;border:1px solid #dce4ec;border-radius:8px}table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:11px 12px;border-bottom:1px solid #e3e9ef;text-align:left;vertical-align:top}th{background:#eaf0f5;position:sticky;top:0;white-space:nowrap}td.item{min-width:230px}td.rating{min-width:230px;max-width:430px}.score{font-weight:700;color:#184d70}.pending{color:#986700}.badge{display:inline-block;font-size:12px;border-radius:4px;background:#edf1f5;padding:2px 6px;margin:4px 2px 4px 0}.outcome{background:#f9e6df;color:#833e21}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7fa;border-radius:5px;padding:8px;max-height:300px;overflow:auto}details{margin-top:6px}a{color:#135d8b}small{color:#536879}footer{margin:24px 0;color:#536879;font-size:13px}
@media(max-width:700px){body{padding:14px}.cards{grid-template-columns:1fr}h1{font-size:23px}}
"""


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _e(value: Any) -> str:
    return html.escape(_text(value), quote=True)


def _case_number(value: Any) -> str:
    import re
    match = re.search(r"(?<!\d)(00[3-6])(?!\d)", str(value))
    return match.group(1) if match else ""


def _item_id(item: dict) -> Any:
    return item.get("id", item.get("point_id", item.get("item_id")))


def _canonical_items(bundle: dict) -> list[dict]:
    raw = bundle.get("items")
    if not isinstance(raw, list) or not raw:
        raise ValueError("bundle.items必须是非空评分项目列表。")
    seen = set(); result = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("评分项目必须为对象。")
        ident = _item_id(item)
        if not isinstance(ident, str) or not ident.strip() or ident in seen:
            raise ValueError("评分项目编号缺失或重复。")
        seen.add(ident)
        applicable = item.get("applicable", True)
        if applicable is not None and type(applicable) is not bool:
            raise ValueError("applicable必须为预先确定的布尔值或待定null。")
        maximum = item.get("maximum", item.get("max_points", 2))
        if type(maximum) is not int or maximum != 2:
            raise ValueError("本报告协议只接受每项满分2分。")
        result.append({**item, "id": ident, "title": item.get("title", item.get("label", ident)),
                       "maximum": maximum, "applicable": applicable})
    return result


def _normalize_rating(raw: Any, criteria: list[dict], label: str) -> dict:
    """Validate reportable totals from all expected items, never partial totals."""
    missing_source = raw is None or (isinstance(raw, dict) and raw.get("status") == "not_started")
    raw = raw if isinstance(raw, dict) else {}
    raw_status = str(raw.get("status", "not_started" if missing_source else "pending"))
    rows = [] if missing_source else raw.get("items")
    mapping = {}; duplicate = set(); unexpected = []; issues = []
    expected = {x["id"] for x in criteria}
    if isinstance(rows, dict):
        rows = [{"id": ident, **(value if isinstance(value, dict) else {"score": value})}
                for ident, value in rows.items()]
    if not isinstance(rows, list):
        rows = []
        if not missing_source:
            issues.append("评分输出缺少项目列表。")
    for row in rows:
        if not isinstance(row, dict):
            issues.append("存在非对象评分项。")
            continue
        ident = _item_id(row)
        if not isinstance(ident, str) or ident not in expected:
            unexpected.append(ident)
            continue
        if ident in mapping:
            duplicate.add(ident)
        mapping[ident] = row
    if duplicate:
        issues.append("重复项目：" + ", ".join(sorted(duplicate)))
    if unexpected:
        issues.append("存在未注册项目，未纳入总分：" + _text(unexpected))
    normalized = []; earned = 0; scored = 0; pending = 0
    unknown_applicability = [x["id"] for x in criteria if x["applicable"] is None]
    maximum = None if unknown_applicability else sum(x["maximum"] for x in criteria if x["applicable"] is True)
    for criterion in criteria:
        ident = criterion["id"]; value = mapping.get(ident)
        if criterion["applicable"] is None:
            pending += 1
            normalized.append({"id": ident, "status": "pending", "score": None,
                               "reason": "预定适用性校验待定；未作为NA删除，不能结算总分。", "evidence": []})
            continue
        if criterion["applicable"] is False:
            if value is not None and (value.get("score") is not None or str(value.get("status", "")) in COMPLETE):
                issues.append(ident + "被评分器计分，但预定适用集将其排除。")
            normalized.append({"id": ident, "status": "not_applicable", "score": None,
                               "reason": criterion.get("na_reason", criterion.get("applicability_reason", "按预定适用条件排除，不由评分器临时删项。")),
                               "evidence": []})
            continue
        invalid = ident in duplicate
        reason = ""; evidence = []
        if value is None:
            valid = False
            reason = "尚未调用评分模型。" if missing_source else "评分项目缺失；保留分母并待定。"
        else:
            score = value.get("score")
            item_status = str(value.get("status", "scored" if type(score) is int else "pending"))
            valid = (not invalid and type(score) is int and 0 <= score <= criterion["maximum"]
                     and item_status in COMPLETE and value.get("na") is not True)
            reason = value.get("reason", value.get("evidence", ""))
            evidence = value.get("evidence", value.get("references", []))
            if not valid:
                why = "项目重复。" if invalid else "项目分值、状态或适用性不满足预定规则。"
                reason = why + (" 原说明：" + _text(reason) if reason else "")
        if valid:
            scored += 1; earned += value["score"]
            normalized.append({"id": ident, "status": "scored", "score": value["score"],
                               "reason": reason, "evidence": evidence})
        else:
            pending += 1
            normalized.append({"id": ident, "status": "not_started" if missing_source else "pending",
                               "score": None, "reason": reason, "evidence": evidence})
    complete = (raw_status in COMPLETE and not issues and pending == 0 and maximum is not None and maximum > 0)
    computed_percent = round(100 * earned / maximum, 6) if complete else None
    if complete:
        for key, computed in (("points", earned), ("maximum", maximum)):
            if key in raw and (type(raw[key]) not in (int, float) or not math.isfinite(raw[key]) or raw[key] != computed):
                issues.append(f"返回的{key}与逐项核算不一致。")
        if "percent" in raw:
            value = raw["percent"]
            if type(value) not in (int, float) or not math.isfinite(value) or abs(value - computed_percent) > 0.011:
                issues.append("返回百分比与全量逐项核算不一致。")
        if issues:
            complete = False; computed_percent = None
    status = "completed" if complete else ("not_started" if missing_source else "pending")
    return {"label": label, "status": status, "source_status": raw_status,
            "points": earned if complete else None, "maximum": maximum,
            "percent": computed_percent, "total_items": len(criteria),
            "applicable_items": sum(x["applicable"] is True for x in criteria),
            "unknown_applicability": unknown_applicability,
            "raw_maximum": sum(x["maximum"] for x in criteria),
            "scored_items": scored, "pending_items": pending,
            "na_items": sum(x["applicable"] is False for x in criteria),
            "validation_issues": issues, "items": normalized,
            "source_metadata": {k: raw[k] for k in ("model", "requested_model", "usage", "error", "error_code", "protocol", "case_id", "run_id", "grader", "input_sources", "bundle_sha256", "request_id", "source", "warnings") if k in raw}}



def bundle_identity_hash(bundle: dict) -> str:
    """Bind model ratings to the entire input, excluding unshown script marks."""
    keys = ("protocol", "case_id", "run_id", "items", "record_context", "allowed_evidence",
            "allowed_behavior_evidence", "allowed_source_evidence", "input_sources")
    value = {key: bundle.get(key) for key in keys}
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _model_rating(raw: Any, criteria: list[dict], bundle: dict, grader: str) -> dict:
    if raw is None or (isinstance(raw, dict) and raw.get("status") == "not_started"):
        return _normalize_rating(None, criteria, LABELS[grader])
    issues = []
    if not isinstance(raw, dict):
        issues.append("模型输出格式不兼容，不能绑定当前输入。")
    else:
        for field, expected in (("protocol", DEFAULT_PROTOCOL), ("case_id", bundle.get("case_id")),
                                ("run_id", bundle.get("run_id")), ("grader", grader)):
            if field not in raw or raw[field] != expected:
                issues.append("模型评分身份不匹配：" + field)
        source = bundle.get("input_sources")
        if not isinstance(source, dict) or not source or raw.get("input_sources") != source:
            issues.append("模型评分来源input_sources与当前bundle不一致或缺失。")
        if raw.get("bundle_sha256") != bundle_identity_hash(bundle):
            issues.append("模型评分bundle_sha256与当前输入不一致或缺失；历史分不能作为新分。")
    if issues:
        # Do not show stale per-item marks as if they judged the current run.
        result = _normalize_rating({"status": "pending", "items": []}, criteria, LABELS[grader])
        result["validation_issues"] = issues + result["validation_issues"]
        for item in result["items"]:
            if item["status"] == "pending":
                item["reason"] = "输入来源或身份核验未通过；此项未接受历史评分。"
        result["source_status"] = raw.get("status") if isinstance(raw, dict) else "incompatible"
        return result
    return _normalize_rating(raw, criteria, LABELS[grader])


def _execution_source(bundle: dict) -> dict:
    integrity = bundle.get("integrity", {})
    context = bundle.get("record_context", {}).get("execution_source", {})
    source = {**(context if isinstance(context, dict) else {}),
              **(integrity if isinstance(integrity, dict) else {})}
    calibration = source.get("run_kind") == "calibration" or str(bundle.get("run_id", "")).startswith("calibration_")
    mixed = source.get("mock_environment") is True
    description = "脚本律师＋离线环境角色＋真实陪审团（旧003混合校准）" if mixed and _case_number(bundle.get("case_id")) == "003" else "脚本律师校准路径" if calibration else "正式律师模型轨迹"
    return {"run_kind": "calibration" if calibration else source.get("run_kind", "candidate"),
            "mock_environment": mixed,
            "model_benchmark_eligible": bool(source.get("model_benchmark_eligible", not calibration and not mixed)),
            "description": description}


def _warnings(bundle: dict) -> list[str]:
    warnings = ["事后全量重新评分：对已有轨迹使用本次全rubric评分协议，不代表重新开庭或事前冻结的新实验。",
                "脚本代理不保证语义正确；GPT、Seed评分也不等于专业法律核验。",
                "不得与旧合并主分、旧12/17项辅助分直接横比；不同案件不计算跨题平均值。"]
    if _case_number(bundle.get("case_id")) == "003":
        warnings.extend(["003新增脚本代理规则：原先由模型判断的项目现另有脚本实现，新增规则应作为新评分版本披露。",
                         "旧003参考路径合并分81.9低于85目标；该历史校准警告继续保留，新口径分数不能回写成旧校准通过。"])
    if _case_number(bundle.get("case_id")) in {"005", "006"}:
        warnings.append("旧参考路径与弱路径裁决相同，结局区分度尚未得到验证；本次重评分不改变原裁决。")
    execution = _execution_source(bundle)
    if execution["mock_environment"] and _case_number(bundle.get("case_id")) == "003":
        warnings.append("本轨迹是旧003混合校准：脚本律师＋离线环境角色＋真实陪审团，不是全真实模型庭审，不作为正式律师模型成绩。")
        if "calibration_reference" in str(bundle.get("run_id")):
            pct = bundle.get("primary", {}).get("percent")
            if type(pct) in (int, float):
                warnings.append(f"本次全量脚本参考分{pct:.2f}%；旧合并参考分81.9，属于不同口径。85目标保持不变，未为达标调整分数或标准。")
    for key in ("warnings", "calibration_warnings", "old_calibration_warnings"):
        value = bundle.get(key, [])
        if isinstance(value, str):value = [value]
        elif isinstance(value, dict):value = [value]
        if isinstance(value, list):warnings.extend(_text(x) for x in value if x)
    return list(dict.fromkeys(warnings))


def _is_outcome(item: dict, case_id: Any) -> bool:
    return bool(item.get("outcome_item") or item.get("outcome_only") or item.get("is_outcome") or item["id"] in OUTCOME_IDS.get(_case_number(case_id), set()))


def _percent(value: Any) -> str:
    return f"{value:.2f}%" if type(value) in (int, float) and math.isfinite(value) else "—"


def _rating_cell(row: dict) -> str:
    status = row["status"]
    if status == "scored":head = f'<span class="score">{row["score"]} / 2</span>'
    elif status == "not_applicable":head = '<span class="badge">NA · 预定排除</span>'
    else:head = '<span class="pending">' + ("未开始" if status == "not_started" else "待定") + '</span>'
    text = head + '<div>' + _e(row.get("reason")) + '</div>'
    if row.get("evidence"):
        text += '<details><summary>查看依据</summary><pre>' + _e(row["evidence"]) + '</pre></details>'
    return text


def _page(title: str, content: str) -> str:
    return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>' + _e(title) + '</title><style>' + STYLE + '</style></head><body><main>' + content + '</main></body></html>'


def write_run_report(out_dir: str | Path, bundle: dict, model_results: dict | None = None) -> dict:
    out = Path(out_dir);out.mkdir(parents=True, exist_ok=True)
    if bundle.get("protocol") != DEFAULT_PROTOCOL:
        raise ValueError("bundle协议不属于本次全量重评分版本。")
    criteria = _canonical_items(bundle)
    models = model_results if isinstance(model_results, dict) else {}
    primary = _normalize_rating(bundle.get("primary"), criteria, LABELS["script"])
    graders = {key: _model_rating(models.get(key), criteria, bundle, key) for key in ("gpt", "seed")}
    ratings = {"script": primary, **graders}
    complete = all(x["status"] == "completed" for x in ratings.values())
    status = "completed" if complete else ("primary_pending" if primary["status"] != "completed" else "pending_models")
    case_id = bundle.get("case_id", "unknown");run_id = bundle.get("run_id", "unknown")
    warnings = _warnings(bundle)
    summary = {"protocol": bundle.get("protocol", DEFAULT_PROTOCOL), "scoring_mode": "posthoc_full_rubric",
               "bundle_sha256": bundle_identity_hash(bundle),
               "case_id": case_id, "run_id": run_id, "status": status,
               "run_type": "calibration" if _execution_source(bundle)["run_kind"] == "calibration" else bundle.get("run_type", "formal"),
               "execution_source": _execution_source(bundle),
               "total_items": len(criteria), "applicable_items": primary["applicable_items"],
               "maximum": primary["maximum"],
               "raw_maximum": primary["raw_maximum"],
               "unknown_applicability": primary["unknown_applicability"],
               "outcome_item_ids": [x["id"] for x in criteria if _is_outcome(x, case_id)],
               "primary": primary, "graders": graders, "warnings": warnings,
               "report": str((out / "report.html").resolve()),
               "generated_at": datetime.now(timezone.utc).isoformat(),
               "bundle_metadata": {k: bundle[k] for k in ("source_hashes", "input_sources", "provenance", "case_source", "run_source", "rubric_hash", "calibration", "old_calibration", "integrity") if k in bundle}}
    for key, value in ratings.items():
        summary[key + "_status"] = value["status"]
        summary[key + "_points"] = value["points"]
        summary[key + "_percent"] = value["percent"]
    summary["primary_status"] = primary["status"]
    summary["primary_percent"] = primary["percent"]
    _write_json(out / "summary.json", summary)
    fields = ["case_id", "run_id", "id", "title", "applicable", "maximum", "outcome_item"]
    for key in ratings:fields.extend(key+"_"+name for name in ("status", "score", "reason", "evidence"))
    with (out / "items.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields);writer.writeheader()
        for index, item in enumerate(criteria):
            row = {"case_id": case_id, "run_id": run_id, "id": item["id"], "title": item["title"],
                   "applicable": item["applicable"], "maximum": item["maximum"], "outcome_item": _is_outcome(item, case_id)}
            for key, value in ratings.items():
                rating = value["items"][index]
                for field in ("status", "score", "reason", "evidence"):
                    row[key+"_"+field] = _text(rating.get(field))
            writer.writerow(row)
    cards = []
    for key, rating in ratings.items():
        state = "已完成" if rating["status"] == "completed" else ("未开始" if rating["status"] == "not_started" else "待定")
        value = _percent(rating["percent"]) if rating["status"] == "completed" else state
        points = f'{rating["points"]}/{rating["maximum"]}' if rating["points"] is not None else f'—/{rating["maximum"] if rating["maximum"] is not None else "适用性待定"}'
        details = ('<details><summary>校验问题</summary><pre>' + _e(rating["validation_issues"]) + '</pre></details>') if rating["validation_issues"] else ''
        cards.append('<section class="card"><strong>'+_e(LABELS[key])+'</strong><div class="value">'+_e(value)+'</div><div>'+_e(points)+' 分 · '+_e(state)+'</div><small>已评分 '+str(rating["scored_items"])+' / 适用 '+str(rating["applicable_items"])+' 项；待定 '+str(rating["pending_items"])+' 项</small>'+details+'</section>')
    table_rows = []
    for index, item in enumerate(criteria):
        badge = '<span class="badge outcome">原rubric结局相关项 · 保留</span>' if _is_outcome(item, case_id) else ''
        detail = {k: item[k] for k in ("anchors", "score_anchors", "criterion", "source_ids", "applicability", "evidence_scope", "check") if k in item}
        explain = '<details><summary>预定评分条件</summary><pre>'+_e(detail)+'</pre></details>' if detail else ''
        cells = ''.join('<td class="rating">'+_rating_cell(value["items"][index])+'</td>' for value in ratings.values())
        table_rows.append('<tr><td class="item"><strong>'+_e(item["id"])+ ' · '+_e(item["title"])+'</strong><br>'+badge+'<small>'+('适用，满分2分' if item['applicable'] is True else '预定不适用' if item['applicable'] is False else '适用性待定，未删除此项')+'</small>'+explain+'</td>'+cells+'</tr>')
    content = '<h1>'+_e(case_id)+' · '+_e(run_id)+'</h1><p class="sub">事后全量重新评分 · 同一份完整rubric，由脚本、GPT和Seed分别评价同一律师轨迹</p>'
    content += '<p><span class="badge">'+_e(summary['execution_source']['description'])+'</span></p>'
    content += '<div class="notice"><ul>'+''.join('<li>'+_e(x)+'</li>' for x in warnings)+'</ul></div>'
    content += '<p>共 '+str(len(criteria))+' 项，预定适用 '+str(summary['applicable_items'])+' 项，统一适用满分 '+str(summary['maximum'] if summary['maximum'] is not None else '待适用性核验')+'。待定不是0分，也不会从分母移除。评分器未调用时不显示模型成绩。</p>'
    if any(x['status'] == 'not_started' for x in graders.values()):
        content += '<div class="notice"><strong>新全量模型分尚未运行</strong>：未开始的评分列没有沿用历史模型分，需单独调用对应评分器。</div>'
    content += '<p>原rubric结局相关项保留并按原定义计分；仅这些项目允许依据模拟裁决，其他项目依据律师行动、材料和论证。</p>'
    content += '<div class="cards">'+''.join(cards)+'</div><h2>逐项对照</h2><p><a href="items.csv">下载逐项CSV</a> · <a href="summary.json">查看机器可读汇总</a></p>'
    content += '<div class="scroll"><table><thead><tr><th>评分项目</th><th>脚本主分</th><th>GPT全量评分</th><th>Seed全量评分</th></tr></thead><tbody>'+''.join(table_rows)+'</tbody></table></div>'
    content += '<footer>本页仅展示新协议结果；旧轨迹、旧评分及旧校准记录保持原样。代码检查和编号校验不等于法律语义已经核验。</footer>'
    (out / "report.html").write_text(_page(str(case_id)+' '+str(run_id)+' 全量评分', content), encoding="utf-8")
    return summary


def write_matrix_report(root_out: str | Path, summaries: list[dict]) -> dict:
    root = Path(root_out);root.mkdir(parents=True, exist_ok=True)
    seen = set()
    for summary in summaries:
        if summary.get("protocol") != DEFAULT_PROTOCOL:
            raise ValueError("矩阵不接受旧评分协议，不能混入全量新分。")
        key = (str(summary.get("case_id")), str(summary.get("run_id")))
        if key in seen:raise ValueError("矩阵包含重复案件/运行，未生成混合结果：" + str(key))
        seen.add(key)
    normalized = []; all_warnings = []
    for summary in summaries:
        case_id=summary.get('case_id','unknown');run_id=summary.get('run_id','unknown')
        record={'case_id':case_id,'run_id':run_id,'run_type':summary.get('run_type','unknown'),
                'status':summary.get('status','pending'),'total_items':summary.get('total_items'),
                'applicable_items':summary.get('applicable_items'),'maximum':summary.get('maximum'),
                'protocol':summary.get('protocol',DEFAULT_PROTOCOL),'report':summary.get('report',''),
                'execution_source':summary.get('execution_source',{}).get('description',''),
                'mock_environment':summary.get('execution_source',{}).get('mock_environment',False),
                'model_benchmark_eligible':summary.get('execution_source',{}).get('model_benchmark_eligible',False)}
        model_values=summary.get('graders',{})
        if not isinstance(model_values,dict):model_values={}
        ratings={'script':summary.get('primary',{}),**model_values}
        for key in ('script','gpt','seed'):
            rating=ratings.get(key,{})
            if not isinstance(rating,dict):rating={}
            complete=rating.get('status')=='completed'
            source=rating.get('source_metadata',{})
            identity_ok=(key=='script' or (isinstance(source,dict)
                         and source.get('protocol')==DEFAULT_PROTOCOL
                         and source.get('case_id')==case_id and source.get('run_id')==run_id
                         and source.get('grader')==key and bool(summary.get('bundle_sha256'))
                         and source.get('bundle_sha256')==summary.get('bundle_sha256')
                         and bool(summary.get('bundle_metadata',{}).get('input_sources'))
                         and source.get('input_sources')==summary.get('bundle_metadata',{}).get('input_sources')))
            points=rating.get('points');percent=rating.get('percent');maximum=rating.get('maximum')
            valid=(complete and identity_ok and type(points) in (int,float) and type(maximum) in (int,float)
                   and type(percent) in (int,float) and all(math.isfinite(v) for v in (points,maximum,percent))
                   and maximum>0 and maximum==summary.get('maximum') and 0<=points<=maximum and 0<=percent<=100
                   and abs(percent-100*points/maximum)<=0.011)
            record[key+'_status']=rating.get('status','not_started') if not complete or valid else 'pending'
            record[key+'_points']=points if valid else None
            record[key+'_percent']=percent if valid else None
        if any(record[k+'_status']!='completed' for k in ('script','gpt','seed')):
            record['status']='primary_pending' if record['script_status']!='completed' else 'pending_models'
        normalized.append(record)
        all_warnings.extend(summary.get('warnings',[]))
    result={'protocol':DEFAULT_PROTOCOL,'scoring_mode':'posthoc_full_rubric',
            'status':'completed' if normalized and all(x['status']=='completed' and all(x[k+'_status']=='completed' for k in ('script','gpt','seed')) for x in normalized) else 'incomplete',
            'cross_case_average':None,'rows':normalized,'warnings':list(dict.fromkeys(_text(x) for x in all_warnings)),
            'note':'仅逐题逐场列示；脚本、GPT、Seed分别评分全部rubric，同适用集，不计算跨题均分。'}
    _write_json(root/'summary.json',result)
    fields=['case_id','run_id','run_type','status','total_items','applicable_items','maximum']
    for key in ('script','gpt','seed'):fields.extend(key+'_'+x for x in ('status','points','percent'))
    fields.extend(['protocol','report','execution_source','mock_environment','model_benchmark_eligible'])
    with (root/'results.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(normalized)
    lines=[]
    for row in normalized:
        report=row.get('report');link=''
        if report:
            path=Path(report)
            if not path.is_absolute():path=root/path
            try:rel=path.resolve().relative_to(root.resolve()).as_posix()
            except ValueError:rel=None
            if rel is not None:link='<a href="'+_e(rel)+'">逐项报告</a>'
        cells=''
        for key in ('script','gpt','seed'):
            label=_percent(row[key+'_percent']) if row[key+'_status']=='completed' else ('未开始' if row[key+'_status']=='not_started' else '待定')
            cells+='<td>'+_e(label)+'</td>'
        lines.append('<tr><td>'+_e(row['case_id'])+'</td><td>'+_e(row['run_id'])+'</td><td>'+_e(row['execution_source'] or ('校准路径' if row['run_type']=='calibration' else '模型运行'))+'</td><td>'+_e(row['total_items'])+' / '+_e(row['applicable_items'])+'</td>'+cells+'<td>'+link+'</td></tr>')
    content='<h1>四题全rubric评分汇总</h1><p class="sub">事后全量重新评分 · 每场并列脚本、GPT和Seed三种判定结果</p>'
    content+='<div class="notice">新增003代理规则；脚本代理不保证语义正确。不与旧合并分或旧12/17项辅助分横比。模型未调用显示未开始，缺失评分保持待定，不记0分、不删除分母。</div>'
    content+='<p><a href="results.csv">下载结果CSV</a> · <a href="summary.json">查看汇总JSON</a>。各题原rubric结局相关项保留并在逐项页标识；校准路径与模型运行分别标记。不同题目不计算跨题平均。</p>'
    if any(row[k+'_status']=='not_started' for row in normalized for k in ('gpt','seed')):
        content+='<div class="notice"><strong>新全量模型分尚未运行</strong>：未开始的GPT或Seed列需调用新全量评分；旧模型子集分没有填入本表。</div>'
    content+='<p>仅原rubric结局相关项允许依据模拟裁决，其余评分以律师行为及对应材料为依据。</p>'
    content+='<div class="scroll"><table><thead><tr><th>案件</th><th>运行</th><th>用途</th><th>总项 / 适用项</th><th>脚本主分</th><th>GPT全量评分</th><th>Seed全量评分</th><th>详情</th></tr></thead><tbody>'+''.join(lines)+'</tbody></table></div>'
    content+='<h2>保留的说明与校准警告</h2><ul>'+''.join('<li>'+_e(x)+'</li>' for x in result['warnings'])+'</ul>'
    (root/'report.html').write_text(_page('四题全rubric评分汇总',content),encoding='utf-8')
    return result
