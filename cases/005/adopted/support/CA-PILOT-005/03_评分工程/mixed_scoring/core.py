"""One mutually exclusive owner per rubric item; two merged judgments.

This module performs no model calls and writes no historical data. The full
rubric's precomputed applicability is shared by both merged scores. Model
results must bind to the exact full or model-subset bundle before reuse.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from full_scoring.model_grade import (
    PROTOCOL as MODEL_PROTOCOL,
    bundle_identity_hash,
    validate_reply,
)
from full_scoring.report import _canonical_items, _model_rating, _normalize_rating

PROTOCOL = "partitioned-rubric-merged-v1"
QUALITY_004 = frozenset({"P11", "P14", "R09", "R10", "S02", "S15", "S17", "S22", "S27", "S28", "S29", "S30"})
COUNTS = {"003": (21, 23), "004": (52, 12), "005": (43, 17), "006": (43, 17)}


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _validate_mapping(bundle: dict, mapping: dict) -> list[dict]:
    items = _canonical_items(bundle)
    if bundle.get("protocol") != MODEL_PROTOCOL or mapping.get("protocol") != PROTOCOL:
        raise ValueError("评分协议不匹配")
    case = bundle.get("case_id")
    if case not in COUNTS or mapping.get("case_id") != case:
        raise ValueError("案件或项目分工不匹配")
    scripts, models = mapping.get("script_ids"), mapping.get("model_ids")
    if not isinstance(scripts, list) or not isinstance(models, list):
        raise ValueError("评分分工必须为编号列表")
    if any(not isinstance(x, str) for x in scripts + models):
        raise ValueError("评分分工包含非法编号")
    if len(set(scripts)) != len(scripts) or len(set(models)) != len(models) or set(scripts) & set(models):
        raise ValueError("脚本项和模型项必须互斥，不能重复计分")
    if set(scripts) | set(models) != {i["id"] for i in items}:
        raise ValueError("项目分工必须完整覆盖本题rubric")
    if (len(scripts), len(models)) != COUNTS[case]:
        raise ValueError("项目数量与注册分工不一致")
    if case == "004":
        expected_models = set(QUALITY_004)
    else:
        field, expected_value = ("scoring", "model") if case == "003" else ("method", "dual_model")
        expected_models = {i["id"] for i in items if isinstance(i.get("native_definition"), dict)
                           and i["native_definition"].get(field) == expected_value}
    if set(models) != expected_models:
        raise ValueError("项目归属与原rubric标记或原004质量集合不同")
    if "mapping_sha256" in mapping:
        fingerprinted = {k: v for k, v in mapping.items() if k != "mapping_sha256"}
        if mapping["mapping_sha256"] != digest(fingerprinted):
            raise ValueError("项目分工指纹核验失败")
    return items


def partition(bundle: dict, case_root: Path) -> dict:
    """Read native rubric annotations; 004 uses the original quality-ID list."""
    case = bundle.get("case_id")
    if case not in COUNTS:
        raise ValueError("未注册案件")
    items = _canonical_items(bundle)
    path = Path(case_root).resolve() / "rubric/rubric.json"
    raw_bytes = path.read_bytes()
    rubric = json.loads(raw_bytes)
    key = "points" if case == "003" else "items" if case == "004" else "criteria"
    native = rubric.get(key)
    if not isinstance(native, list):
        raise ValueError("原rubric缺少项目列表")
    registry = {}
    for item in native:
        if not isinstance(item, dict):
            raise ValueError("原rubric项目格式无效")
        ident = item.get("point_id", item.get("item_id", item.get("id")))
        if not isinstance(ident, str) or not ident or ident in registry:
            raise ValueError("原rubric编号缺失或重复")
        registry[ident] = item
    if set(registry) != {i["id"] for i in items}:
        raise ValueError("原rubric与当前轨迹评分输入的项目集合不同")
    scripts, models = [], []
    for item in items:
        ident = item["id"]
        definition = registry[ident]
        if item.get("native_definition") != definition:
            raise ValueError("原rubric与冻结输入内容不一致：" + ident)
        if case == "003":
            method = definition.get("scoring")
            if method not in {"script", "model"}:
                raise ValueError("003原scoring标记未知：" + ident)
            is_model = method == "model"
        elif case == "004":
            is_model = ident in QUALITY_004
        else:
            method = definition.get("method")
            if method not in {"script", "dual_model"}:
                raise ValueError("原method标记未知：" + ident)
            is_model = method == "dual_model"
        (models if is_model else scripts).append(ident)
    policy = ("原003 rubric.scoring字段；T17保留原model归属。" if case == "003" else
              "原004固定12项质量集合改为模型唯一计分来源；其余52项取脚本。此为新的互斥合并，原004本身是脚本主分与质量分另列。" if case == "004" else
              "原rubric.method字段：script为脚本，dual_model为两个模型独立评价。")
    result = {"protocol": PROTOCOL, "case_id": case,
              "script_ids": scripts, "model_ids": models,
              "counts": {"script": len(scripts), "model": len(models), "total": len(items)},
              "policy": policy, "source_rubric_path": str(path),
              "source_rubric_sha256": hashlib.sha256(raw_bytes).hexdigest(),
              "applicability": "preserved_from_full_bundle_program_rules",
              "additional_percentage_penalty": False,
              "note": "按互斥项目原始0/1/2分合并；不额外沿用旧003严重错误百分比扣减。"}
    _validate_mapping(bundle, result)
    result["mapping_sha256"] = digest(result)
    return result


def make_model_bundle(bundle: dict, mapping: dict) -> dict:
    """Keep complete evidence, but only expose the assigned model criteria."""
    _validate_mapping(bundle, mapping)
    selected = set(mapping["model_ids"])
    result = copy.deepcopy(bundle)
    result["items"] = [i for i in result["items"] if i["id"] in selected]
    result.pop("primary", None)
    result["grading_scope"] = {"aggregation_protocol": PROTOCOL,
                               "type": "assigned_model_items_only",
                               "script_scores_supplied": False,
                               "mapping_sha256": mapping.get("mapping_sha256"),
                               "full_bundle_sha256": bundle_identity_hash(bundle)}
    # Keep MODEL_PROTOCOL because the unchanged transport grader validates it.
    # The actual subset items are in its binding hash; it is not a full review.
    return result


def _pending_rating(criteria: list[dict], reason: str, source_kind: str = "rejected") -> dict:
    result = _normalize_rating({"status": "pending", "items": []}, criteria, "模型负责项")
    result["validation_issues"] = [reason]
    result["source_kind"] = source_kind
    for row in result["items"]:
        if row["status"] != "not_applicable":
            row["reason"] = reason
    return result


def validate_model_result(bundle: dict, mapping: dict, raw: dict | None, grader: str) -> dict:
    """Accept exact completed full-review caches or exact subset-review results.

    Full-review rows retain their original hash and provenance. This never
    relabels the request as a subset request or silently fills missing items.
    """
    if grader not in {"gpt", "seed"}:
        raise ValueError("评分器必须为gpt或seed")
    _validate_mapping(bundle, mapping)
    subset = make_model_bundle(bundle, mapping)
    criteria = _canonical_items(subset)
    if raw is None or (isinstance(raw, dict) and raw.get("status") == "not_started"):
        result = _normalize_rating(None, criteria, "GPT模型项" if grader == "gpt" else "Seed模型项")
        result["source_kind"] = "not_started"
        return result
    if not isinstance(raw, dict):
        return _pending_rating(criteria, "模型评分格式无效，未接受该结果")
    original_hash = raw.get("bundle_sha256")
    if original_hash == bundle_identity_hash(bundle):
        source_bundle, source_kind = bundle, "full_review_projection"
        if raw.get("status") != "completed":
            return _pending_rating(criteria, "全量历史评分尚未完整通过校验，未提取为子集分")
    elif original_hash == bundle_identity_hash(subset):
        source_bundle, source_kind = subset, "model_subset_review"
    else:
        return _pending_rating(criteria, "模型评分输入指纹与本轨迹的全量或指定子集均不匹配")
    source_criteria = _canonical_items(source_bundle)
    # Existing report validator checks protocol, case, run, grader and sources.
    normalized = _model_rating(raw, source_criteria, source_bundle, grader)
    if normalized.get("validation_issues"):
        return _pending_rating(criteria, "模型评分身份、项目结构或汇总校验失败：" + canonical(normalized["validation_issues"]))
    if source_kind == "full_review_projection" and normalized["status"] != "completed":
        return _pending_rating(criteria, "全量历史评分未完整通过校验，不能作为新合并评分的来源")
    raw_rows = raw.get("items")
    if not isinstance(raw_rows, list):
        return _pending_rating(criteria, "模型评分缺少逐项列表")
    applicable = [i for i in source_criteria if i["applicable"] is True]
    expected = {i["id"] for i in applicable}
    applicable_rows = [row for row in raw_rows if isinstance(row, dict) and row.get("id") in expected]
    valid_rows, ref_issues = validate_reply({"items": applicable_rows}, applicable, source_bundle)
    if source_kind == "full_review_projection" and ref_issues:
        return _pending_rating(criteria, "全量评分引用或逐项内容校验失败：" + canonical(ref_issues))
    # A source item's pending status cannot be changed into scored by a valid
    # looking numeric payload. Merge both status and source-membership checks.
    original = {r["id"]: r for r in normalized["items"]}
    checked = {}
    for row in valid_rows:
        if original.get(row["id"], {}).get("status") not in {"scored", "completed", "complete"}:
            row = {**row, "status": "pending", "score": None,
                   "reason": "原评分项目尚未通过校验，保留待定。"}
        checked[row["id"]] = row
    projected = []
    for item in criteria:
        if item["applicable"] is not True:
            projected.append(original[item["id"]])
        else:
            projected.append(checked[item["id"]])
    selected_ids = {i["id"] for i in criteria}
    selected_issues = [i for i in ref_issues if i.get("id") in selected_ids or i.get("id") is None]
    result = _normalize_rating({"status": raw.get("status", "pending"), "items": projected}, criteria,
                               "GPT模型项" if grader == "gpt" else "Seed模型项")
    result["validation_issues"].extend(selected_issues)
    if selected_issues:
        result.update(status="pending", points=None, percent=None)
    result["source_kind"] = source_kind
    result["source_metadata"] = {k: copy.deepcopy(raw[k]) for k in
                                 ("protocol", "case_id", "run_id", "grader", "model", "requested_model",
                                  "input_sources", "bundle_sha256", "input_sha256", "usage", "status") if k in raw}
    result["projection_note"] = ("从已完成全量评审中提取指定模型项目；未声称曾以子集提示重新评分。"
                                 if source_kind == "full_review_projection" else "评分请求仅包含模型负责的rubric项目。")
    return result


def _script_rating(bundle: dict, mapping: dict) -> dict:
    selected = set(mapping["script_ids"])
    criteria = [i for i in _canonical_items(bundle) if i["id"] in selected]
    raw = bundle.get("primary", {})
    rows = raw.get("items", []) if isinstance(raw, dict) else []
    if not isinstance(rows, list):
        rows = []
    kept = [r for r in rows if isinstance(r, dict) and r.get("id") in selected]
    # Recompute only assigned rows; the old all-item percentage is irrelevant.
    return _normalize_rating({"status": "completed", "items": kept}, criteria, "共享脚本项")


def _merge_one(items: list[dict], mapping: dict, scripts: dict, models: dict, grader: str) -> dict:
    script_ids = set(mapping["script_ids"])
    script_map = {x["id"]: x for x in scripts["items"]}
    model_map = {x["id"]: x for x in models["items"]}
    rows = []
    for item in items:
        is_script = item["id"] in script_ids
        row = copy.deepcopy((script_map if is_script else model_map)[item["id"]])
        row.update(title=item["title"], maximum=item["maximum"], source="script" if is_script else "model",
                   grader="script" if is_script else grader)
        rows.append(row)
    rating = _normalize_rating({"status": "completed", "items": rows}, items,
                               "脚本＋GPT" if grader == "gpt" else "脚本＋Seed")
    # Keep explicit owner and original source explanation in the final item map.
    details = {r["id"]: r for r in rows}
    for row in rating["items"]:
        row.update({k: details[row["id"]][k] for k in ("title", "maximum", "source", "grader")})
    issues = list(scripts.get("validation_issues", [])) + list(models.get("validation_issues", []))
    model_applicable = any(i["applicable"] is True and i["id"] not in script_ids for i in items)
    if issues or (model_applicable and models["status"] != "completed"):
        rating.update(status="pending", points=None, percent=None)
    rating["validation_issues"].extend(issues)
    rating["earned_valid_points"] = sum(r["score"] for r in rows if r["status"] == "scored" and type(r.get("score")) is int)
    rating["script_points"] = scripts.get("points")
    rating["model_points"] = models.get("points")
    rating["script_maximum"] = scripts.get("maximum")
    rating["model_maximum"] = models.get("maximum")
    rating["model_source_kind"] = models.get("source_kind")
    return rating


def combine(bundle: dict, mapping: dict, gpt_result: dict | None = None,
            seed_result: dict | None = None, provenance: dict | None = None) -> dict:
    """Combine mutually exclusive raw points; never average two percentages."""
    items = _validate_mapping(bundle, mapping)
    script = _script_rating(bundle, mapping)
    model_ratings = {g: validate_model_result(bundle, mapping, r, g)
                     for g, r in (("gpt", gpt_result), ("seed", seed_result))}
    scores = {g: _merge_one(items, mapping, script, model_ratings[g], g) for g in ("gpt", "seed")}
    warnings = ["合并采用互斥项目的原始得分之和；不把完整脚本总分与模型分相加，也不平均两部分百分比。",
                "程序确定的适用性与分母在两份成绩中一致；模型无效或缺失项保持待定，不转为NA或零分。",
                "不额外执行旧003严重错误百分比扣减；本协议不是旧003最终分公式的逐字复刻。",
                "脚本代理和模型判断均不等于法律标准答案；引用编号有效不保证论证语义成立。"]
    if bundle["case_id"] == "004":
        warnings.append("004由原64项脚本＋12项另列，改成52项脚本＋12项模型的互斥合并；这是新评分协议。")
    if bundle["case_id"] == "003":
        warnings.append("003原参考路径81.9未达到85目标的历史校准警告保留，新汇总不回写旧校准。")
    if bundle["case_id"] in {"005", "006"}:
        warnings.append("原参考路径与弱路径裁决相同；本次评分合并不改变原裁决或证明结局区分度。")
    if any(r.get("source_kind") == "full_review_projection" for r in model_ratings.values()):
        warnings.append("至少一份模型子集分来自已完成全量评审的事后提取；来源保留，不能声称所有评分请求都是子集提示。")
    return {"protocol": PROTOCOL, "case_id": bundle["case_id"], "run_id": bundle["run_id"],
            "status": "completed" if all(r["status"] == "completed" for r in scores.values()) else "pending",
            "mapping": copy.deepcopy(mapping), "items": copy.deepcopy(items),
            "script": script, "model_ratings": model_ratings, "scores": scores,
            "provenance": copy.deepcopy(provenance or {}), "warnings": warnings,
            "input_sources": copy.deepcopy(bundle.get("input_sources", {})),
            "bundle_sha256": bundle_identity_hash(bundle),
            "execution_source": copy.deepcopy(bundle.get("integrity", {})),
            "additional_percentage_penalty": False}
