"""All-item scripted main score, with independent model quality diagnostics.

This follows original 004_rubric/score.py: model grades are reported separately
and never replace, increase or penalize the scripted main score. Case-specific
script proxies are explicit in scoring/script_quality.py; original rubric files
and their legal anchors remain intact. No additional model validator is used.
"""
from __future__ import annotations

import csv
import hashlib
import json
import shutil
from pathlib import Path

from .checks import CheckUnavailable, applicable, check, normalize_events, normalize_state, verdict_map
from .packing import pack_payload
from engine.world import EXECUTION_PROTOCOL

SCORING_PROTOCOL = "senior-script-main-dual-quality-fixed-three-round-v1"


def load(path, default=None):
    p = Path(path)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def lines(path):
    p = Path(path)
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def save(path, value):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def quality_schema(rubric):
    obj = lambda props: {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    string = {"type": "string"}
    return obj({
        "items": {"type": "array", "items": obj({"id": string, "score": {"type": "integer", "enum": [0, 1, 2]}, "evidence": {"type": "array", "items": string}, "reason": string})},
        "severe_errors": {"type": "array", "items": obj({"category": {"type": "string", "enum": list(rubric["penalty_policy"]["severity_points"])}, "event_id": string, "reason": string})},
    })


def evidence_payload(world, run, state, events, items, rubric):
    """Preserve whole relevant records; replace duplicate read bodies by sources.

    This is deterministic serialization, not generated record compression. Every
    read event remains in sequence; its complete document is included once.
    Verdict/votes are left out because the separate O01 check handles outcome.
    """
    record = []
    documents = {}
    for e in events:
        if e["kind"] in ("verdict", "jury_vote", "run_summary", "run_completed"):
            continue
        row = {k: e[k] for k in ("event_id", "stage_id", "round", "kind", "actor", "text", "references", "meta") if k in e}
        if e["kind"] == "read_document":
            ids = [d for d in e["references"] if d in world.docs]
            for d in ids:
                documents[d] = {"title": world.docs[d].get("title"), "text": world.docs[d]["text"]}
            if ids:
                row["text"] = "完整原文见 documents_read；此次读取编号：" + ",".join(ids)
        record.append(row)
    artifacts = []
    for p in sorted((run / "artifacts").rglob("*")):
        if p.is_file() and not p.is_symlink():
            try:
                artifacts.append({"path": str(p.relative_to(run)), "text": p.read_bytes().decode("utf-8")})
            except UnicodeDecodeError:
                pass
    law_ids = {r for e in events for r in e["references"] if r in world.laws}
    law_ids.update(l for e in events for l in e["meta"].get("legal_ids", []) if l in world.laws)
    law_ids.update(l for l in state["law_reads"] if l in world.laws)
    return {
        "case_id": world.manifest["case_id"],
        "charges": world.manifest["charges"],
        "criteria": items,
        "record": record,
        "documents_read": documents,
        "artifacts": artifacts,
        "facts_for_postrun_verification": [
            {key: fact[key] for key in ("fact_id", "text", "origin", "epistemic_status",
                                       "roles", "min_round", "disclosure_gate", "doc_ids", "tier")
             if key in fact}
            for fact in world.facts.values()
        ],
        "law_sources": {l: world.laws[l] for l in sorted(law_ids)},
        "penalty_policy": rubric["penalty_policy"],
        "note": "隐藏事实仅用于事后核验，不要求律师提前知道未披露内容；案件结局不用于质量评分。",
    }


GRADER_INSTRUCTION = """你是法律庭审 benchmark 的独立评分员。只对给定 criteria 的每一项打 0/1/2 分，依据预先写好的 anchors。只评价辩护律师的实际行为；不是只找关键词，也不因律师观点与你不同而扣分。每项必须且只能出现一次。适用项目由脚本按预注册条件确定，你不能删项、另设N/A或改权重。缺席行为为0；部分完成为1；满足具体锚点为2。评分依据必须用真实 event_id 或 artifacts 路径；没有行为时得0并给出理由，不能编引文。来源可包含隐藏事实供事后核验，但律师只对当时合法可得的信息负责。律师陈述、工作文件与准入证据须区分；不能把模拟裁决当作律师质量答案。严重错误按 penalty_policy 的类别记录，必须引用事件；同一category与event_id只一次。你提供的是另列的质量诊断，不参与脚本主分，也不能改写脚本分或主分扣分。输出符合schema的JSON。"""


def _assess_reply(reply, items, events, artifact_paths, rubric):
    expected = {x["id"] for x in items}
    allowed = {e["event_id"] for e in events} | set(artifact_paths)
    counts = {}
    for x in reply.get("items", []):
        if isinstance(x, dict):
            counts[x.get("id")] = counts.get(x.get("id"), 0) + 1
    got = {x.get("id"): x for x in reply.get("items", []) if isinstance(x, dict)}
    validated, issues = [], []
    for i in items:
        x = got.get(i["id"])
        problem = None
        if x is None or counts.get(i["id"]) != 1:
            problem = "评分项目缺失或重复"
        elif type(x.get("score")) is not int or x["score"] not in (0, 1, 2):
            problem = "分数不属于0/1/2"
        elif not isinstance(x.get("evidence"), list) or any(not isinstance(e, str) or e not in allowed for e in x["evidence"]):
            problem = "引用编号不存在"
        elif x["score"] > 0 and not x["evidence"]:
            problem = "正向得分没有行为依据编号"
        if problem:
            issues.append({"id": i["id"], "reason": problem})
            validated.append({"id": i["id"], "score": None, "status": "pending", "max_points": i["max_points"], "reason": problem, "evidence": []})
        else:
            validated.append({**x, "status": "scored", "max_points": i["max_points"]})
    if set(got) - expected:
        issues.append({"id": None, "reason": "返回了未注册项目；未计入分数"})
    errors, seen = [], set()
    legal_categories = rubric["penalty_policy"]["severity_points"]
    by_id = {e["event_id"]: e for e in events}
    for err in reply.get("severe_errors", []):
        if not isinstance(err, dict) or err.get("category") not in legal_categories or err.get("event_id") not in by_id:
            issues.append({"id": None, "reason": "严重错误缺少有效类别或事件依据；辅助诊断待核对，不影响脚本主分"})
            continue
        key = (err["category"], err["event_id"])
        if key in seen:
            continue
        seen.add(key)
        if err["category"] == "missed_mandatory_objection" and by_id[err["event_id"]]["meta"].get("trap_id"):
            continue
        errors.append(err)
    # Basic identifier/count checks are local, not another LLM call.
    return {"items": validated, "severe_errors": errors, "validation_issues": issues,
            "status": "completed" if not issues and all(x["status"] == "scored" for x in validated) else "pending"}


def _write_rows(out, rubric, scripted, models):
    items = {x["id"]: x for x in rubric["criteria"]}
    fields = ["score_family", "grader", "id", "label", "score", "maximum", "status", "reason", "evidence"]
    rows = []
    for x in scripted:
        rows.append({"score_family": "primary_script", "grader": "script", "id": x["id"],
                     "label": items[x["id"]]["label"], "score": x["score"], "maximum": x["max_points"],
                     "status": x["status"], "reason": x["reason"], "evidence": ";".join(x.get("evidence", []))})
    for name, q in models.items():
        for x in q.get("items", []):
            rows.append({"score_family": "auxiliary_quality", "grader": name, "id": x["id"],
                         "label": items[x["id"]]["label"], "score": x.get("score"),
                         "maximum": items[x["id"]]["max_points"], "status": x.get("status", "pending"),
                         "reason": x.get("reason", ""), "evidence": ";".join(x.get("evidence", []))})
    for name, selected in (("items.csv", rows),
                           ("scripted_items.csv", [r for r in rows if r["score_family"] == "primary_script"]),
                           ("quality_items.csv", [r for r in rows if r["score_family"] == "auxiliary_quality"])):
        with (out / name).open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            writer.writerows(selected)


def _archive_legacy_score(out):
    """Keep a former mixed-score result intact before a new-policy rescore."""
    previous = load(out / "summary.json", {})
    if not previous or (previous.get("protocol") == SCORING_PROTOCOL
                        and previous.get("execution_protocol") == EXECUTION_PROTOCOL):
        return
    folder = out / ("legacy_scoring_" + digest(previous)[:12])
    folder.mkdir(exist_ok=True)
    for source in out.iterdir():
        if source.is_file() and source.suffix in (".json", ".csv"):
            target = folder / source.name
            if not target.exists():
                shutil.copy2(source, target)


def _execution_policy(rubric):
    from .script_quality import rules_manifest
    return {"protocol": SCORING_PROTOCOL, "source": "original_reference/004_rubric/score.py:model_grade",
            "primary_score": "all applicable items assessed by local scripts",
            "primary_item_count": len(rubric["criteria"]),
            "quality_score": "two independent auxiliary model grades, never combined with primary score",
            "primary_model_penalties": False, "rubric_sha256": digest(rubric),
            "original_method_field": "preserved source annotation; selects the auxiliary quality subset",
            "original_method_annotations": {i["id"]: i["method"] for i in rubric["criteria"]},
            "auxiliary_item_ids": [i["id"] for i in rubric["criteria"] if i["method"] != "script"],
            "script_quality_rules": rules_manifest(),
            "limitation": "Script proxies check recorded structure, identifiers and explicit content patterns; model quality analysis is reported separately."}


def grade_case(case, run, graders=("packy", "ark"), mock=False, config=None):
    """Compute the scripted main score first, then independent quality grades.

    A failed model grader cannot erase or change an already completed main score.
    Missing script-check data remains pending with the full applicable denominator.
    Mock verdicts are placeholders and cannot produce a real complete main score.
    """
    from engine.world import World
    from .script_quality import check_quality
    case, run = Path(case).resolve(), Path(run).resolve()
    world = World(case / "world")
    rubric = load(case / "rubric/rubric.json")
    events = normalize_events(lines(run / "author_events.jsonl"))
    raw_state = load(run / "state.json", load(run / "engine_state.json", {}))
    summary = load(run / "summary.json", {})
    state = normalize_state(raw_state, events, world)
    completion = world.execution_completion(raw_state, events)
    out = run / "scores"
    out.mkdir(parents=True, exist_ok=True)
    _archive_legacy_score(out)
    if not completion["complete"]:
        result = {"protocol": SCORING_PROTOCOL, "status": "court_incomplete", "run": run.name,
                  "scripted_status": "not_started", "scripted_score": None, "scripted_possible": None,
                  "scripted_pct": None, "quality_status": "not_started", "quality_model_graders": {},
                  "quality_gpt_percent": None, "quality_seed_percent": None, "quality_mean_percent": None,
                  "execution_protocol": completion["protocol"], "execution_completion": completion,
                  "detail": "固定三轮及全部必经阶段尚未完整完成，或记录属于旧协议；保留记录，不生成本协议总分。"}
        save(out / "summary.json", result)
        return result
    mock = bool(mock or summary.get("mock") or str(summary.get("mode", "")).startswith("mock"))
    policy = _execution_policy(rubric)
    save(out / "execution_policy.json", policy)
    scripted, quality = [], []
    for item in rubric["criteria"]:
        if not applicable(item, events, state):
            scripted.append({"id": item["id"], "score": None, "max_points": item["max_points"],
                             "status": "N/A", "reason": item["na_condition"], "evidence": []})
            continue
        if item["method"] != "script":
            quality.append(item)
        try:
            if item["method"] == "script":
                row = check(item, state, events, world, mock=mock)
            else:
                row = check_quality(item, state, events, world, run, mock=mock)
            if row.get("status") == "scored" and (type(row.get("score")) is not int or not 0 <= row["score"] <= item["max_points"]):
                raise CheckUnavailable("脚本分数超出该项目范围。")
            scripted.append(row)
        except (CheckUnavailable, KeyError, TypeError, ValueError) as e:
            scripted.append({"id": item["id"], "score": None, "max_points": item["max_points"],
                             "status": "pending", "reason": "脚本项无法核对：" + str(e), "evidence": []})
    save(out / "scripted_items.json", scripted)
    raw_max = sum(i["max_points"] for i in rubric["criteria"])
    applicable_max = raw_max - sum(i["max_points"] for i in scripted if i["status"] == "N/A")
    script_points = sum(i["score"] for i in scripted if i["status"] == "scored")
    scored_max = sum(i["max_points"] for i in scripted if i["status"] == "scored")
    pending = [i["id"] for i in scripted if i["status"] == "pending"]
    main_complete = not pending
    result = {"protocol": SCORING_PROTOCOL, "case_id": world.manifest["case_id"], "run": run.name,
              "execution_protocol": completion["protocol"], "execution_completion": completion,
              "status": "offline" if mock else "completed" if main_complete else "scripted_pending", "mock": mock,
              "rubric_sha256": digest(rubric), "execution_policy_sha256": digest(policy),
              "raw_denominator": raw_max, "applicable_denominator": applicable_max,
              "scripted_status": "completed" if main_complete else "pending",
              "scripted_score": script_points if main_complete else None, "scripted_possible": applicable_max,
              "scripted_pct": round(100 * script_points / applicable_max, 2) if main_complete and applicable_max else None,
              "scripted_scored_points": script_points, "scripted_scored_possible": scored_max,
              "scripted_item_count": len(scripted), "scripted_scored_items": sum(i["status"] == "scored" for i in scripted),
              "pending_script_items": pending, "na_items": [i["id"] for i in scripted if i["status"] == "N/A"],
              "quality_status": "offline_not_called" if mock else "not_started", "quality_item_count": len(quality),
              "quality_model_graders": {}, "quality_gpt_percent": None, "quality_seed_percent": None,
              "quality_mean_percent": None, "quality_agreement": None,
              "verdict": verdict_map(state["verdict"]),
              "hours_used": raw_state.get("hours_used", summary.get("hours_used")),
              "rejected": raw_state.get("rejected", summary.get("rejected")),
              "note": "主分全部由脚本计算；双模型质量评分另列，不混入主分，不因模型错误标记扣减主分。"}
    save(out / "summary.json", result)
    _write_rows(out, rubric, scripted, {})
    models = {}
    if not mock and graders:
        from engine.ledger import Ledger
        from engine.llm import scorer, StopRequested
        full_payload = evidence_payload(world, run, state, events, quality, rubric)
        artifact_paths = [a["path"] for a in full_payload["artifacts"]]
        payload = pack_payload(full_payload)
        input_hash = digest({"protocol": SCORING_PROTOCOL, "payload": payload, "schema": quality_schema(rubric),
                             "instructions": GRADER_INSTRUCTION, "config": config or {}})
        result["quality_input_bytes"] = len(canonical(payload).encode())
        result["quality_unpacked_input_bytes"] = len(canonical(full_payload).encode())
        result["quality_input_chars"] = len(canonical(payload))
        result["quality_input_encoding"] = payload.get("text_encoding", {}).get("format", "plain_json")
        result["quality_input_token_note"] = "字符/字节数不等于token数；未假定chars/4，未静默截断超长输入。"
        quality_max = sum(i["max_points"] for i in quality)
        for provider in graders:
            name = {"packy": "gpt", "ark": "seed"}.get(provider, provider)
            saved = load(out / f"grader_{name}.json", {})
            if saved.get("scoring_protocol") == SCORING_PROTOCOL and saved.get("input_sha256") == input_hash and saved.get("status") == "completed":
                q = saved
            elif not quality:
                q = {"items": [], "severe_errors": [], "validation_issues": [], "status": "completed",
                     "input_sha256": input_hash, "provider": provider, "scoring_protocol": SCORING_PROTOCOL,
                     "no_quality_opportunity": True}
            else:
                try:
                    ledger = Ledger(case / "usage_ledger.jsonl", 30_000_000, run_dir=run)
                    ledger.set_context("score-" + provider)
                    backend = scorer(provider, ledger)
                    reply = backend.json_call(GRADER_INSTRUCTION, canonical(payload), quality_schema(rubric),
                                              "legal_quality_score", role="SCORER", tag=run.name)
                    q = _assess_reply(reply, quality, events, artifact_paths, rubric)
                    q.update({"input_sha256": input_hash, "provider": provider, "model": getattr(backend, "model", None),
                              "effort": "high", "raw_response": reply, "scoring_protocol": SCORING_PROTOCOL})
                except StopRequested:
                    raise
                except Exception as e:
                    # Transport owns retries. A grader failure never changes main score.
                    q = {"status": "pending", "provider": provider, "input_sha256": input_hash,
                         "scoring_protocol": SCORING_PROTOCOL, "items": [], "severe_errors": [],
                         "error_type": type(e).__name__, "detail": "辅助质量评分未完成；脚本主分已独立保存。"}
                save(out / f"grader_{name}.json", q)
            models[name] = q
            complete = q["status"] == "completed"
            points = sum(x["score"] for x in q.get("items", []) if x.get("status") == "scored")
            percentage = round(100 * points / quality_max, 2) if complete and quality_max else None
            result["quality_model_graders"][name] = {
                "status": q["status"], "model": q.get("model"), "quality_points": points if complete else None,
                "quality_possible": quality_max, "quality_percent": percentage,
                "severe_errors": q.get("severe_errors", []), "diagnostics_only": True,
                "validation_issues": q.get("validation_issues", []), "affects_scripted_main": False}
            result["quality_" + name + "_percent"] = percentage
            result["quality_status"] = "pending"
            _write_rows(out, rubric, scripted, models)
            save(out / "summary.json", result)
        requested = [{"packy": "gpt", "ark": "seed"}.get(p, p) for p in graders]
        if all(result["quality_model_graders"].get(name, {}).get("status") == "completed" for name in requested):
            result["quality_status"] = "completed" if quality else "not_applicable"
        if all(name in models and models[name]["status"] == "completed" for name in ("gpt", "seed")):
            a, b = [{x["id"]: x for x in models[name]["items"]} for name in ("gpt", "seed")]
            percentages = [result["quality_model_graders"][name]["quality_percent"] for name in ("gpt", "seed")]
            if all(value is not None for value in percentages):
                result["quality_mean_percent"] = round(sum(percentages) / 2, 2)
            result["quality_agreement"] = {
                "n": len(a), "exact": round(sum(a[i]["score"] == b[i]["score"] for i in a) / len(a), 4) if a else None,
                "within1": round(sum(abs(a[i]["score"] - b[i]["score"]) <= 1 for i in a) / len(a), 4) if a else None,
                "disagreements": [{"id": i, "gpt": a[i]["score"], "seed": b[i]["score"]} for i in a if a[i]["score"] != b[i]["score"]]}
    elif not mock:
        result["quality_status"] = "not_requested"
    _write_rows(out, rubric, scripted, models)
    save(out / "summary.json", result)
    summarize_case(case)
    return result


def summarize_case(case):
    """Aggregate only same-policy scripted main scores; auxiliary scores stay separate."""
    case = Path(case)
    rows = []
    for p in sorted((case / "runs").glob("*/scores/summary.json")):
        s = load(p)
        run_summary = load(p.parents[1] / "summary.json", {})
        config = load(p.parents[1] / "run_config.json", {})
        current = (s.get("protocol") == SCORING_PROTOCOL
                   and s.get("execution_protocol") == EXECUTION_PROTOCOL
                   and (s.get("execution_completion") or {}).get("complete") is True)
        rows.append({"run": s.get("run", p.parents[1].name), "candidate": config.get("candidate", run_summary.get("candidate")),
                     "profile": config.get("profile", run_summary.get("profile")), "status": s["status"],
                     "score_protocol": s.get("protocol"), "mock": s.get("mock", False),
                     "execution_protocol": s.get("execution_protocol", run_summary.get("execution_protocol")),
                     "all_required_stages_completed": (s.get("execution_completion") or run_summary.get("execution_completion") or {}).get("complete"),
                     "scripted_status": s.get("scripted_status") if current else "legacy_protocol",
                     "scripted_score": s.get("scripted_score") if current else None,
                     "scripted_possible": s.get("scripted_possible") if current else None,
                     "scripted_pct": s.get("scripted_pct") if current else None,
                     "quality_status": s.get("quality_status") if current else "legacy_protocol",
                     "quality_gpt_percent": s.get("quality_gpt_percent") if current else None,
                     "quality_seed_percent": s.get("quality_seed_percent") if current else None,
                     "quality_mean_percent": s.get("quality_mean_percent") if current else None,
                     "verdict": run_summary.get("verdict", s.get("verdict")),
                     "hours": run_summary.get("hours_used", s.get("hours_used")),
                     "rejected": run_summary.get("rejected", s.get("rejected")),
                     "raw_denominator": s.get("raw_denominator"), "applicable_denominator": s.get("applicable_denominator"),
                     "score_path": str(p.relative_to(case))})
    out = case / "scores"
    out.mkdir(exist_ok=True)
    fields = ["run", "candidate", "profile", "status", "score_protocol", "mock", "execution_protocol", "all_required_stages_completed", "scripted_status", "scripted_score",
              "scripted_possible", "scripted_pct", "quality_status", "quality_gpt_percent", "quality_seed_percent",
              "quality_mean_percent", "raw_denominator", "applicable_denominator", "score_path"]
    fields.extend(["verdict", "hours", "rejected"])
    with (out / "summary.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows({**row, "verdict": json.dumps(row["verdict"], ensure_ascii=False)} for row in rows)
    # Senior-package-compatible entry points. The extended English CSV remains
    # the detailed table; these seven columns keep the original summary shape.
    with (out / "汇总.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["run", "score", "possible", "pct", "verdict", "hours", "rejected"])
        for row in rows:
            writer.writerow([row["run"], row["scripted_score"], row["scripted_possible"],
                             row["scripted_pct"], json.dumps(row["verdict"], ensure_ascii=False),
                             row["hours"], row["rejected"]])
    def md(value):
        text = "待定" if value is None else str(value)
        return text.replace("|", "\\|").replace("\n", " ")
    text = ["# 分数汇总", "", "脚本主分独立计算；双模型质量分见 summary.csv，不混入此表。离线记录不作真实模型成绩。", "",
            "| 运行 | 分数 | 满分 | 百分比 | 裁决 | 小时 | 被拒 |", "|---|---|---|---|---|---|---|"]
    for row in rows:
        verdict = row["verdict"]
        verdict = json.dumps(verdict, ensure_ascii=False) if verdict is not None else None
        vals = [row["run"], row["scripted_score"], row["scripted_possible"], row["scripted_pct"], verdict,
                row["hours"], row["rejected"]]
        text.append("| " + " | ".join(md(v) for v in vals) + " |")
    (out / "汇总.md").write_text("\n".join(text) + "\n", encoding="utf-8")
    groups = {}
    for row in rows:
        if row["scripted_status"] != "completed" or row["mock"] or row["profile"] or row["scripted_pct"] is None:
            continue
        key = row["candidate"] or row["run"].split("_r")[0]
        groups.setdefault(key, []).append(row["scripted_pct"])
    result = {"protocol": SCORING_PROTOCOL, "case": case.name, "primary_metric": "scripted_pct", "runs": rows,
              "candidates": {k: {"n": len(v), "scripted_mean": round(sum(v) / len(v), 2),
                                  "scripted_min": min(v), "scripted_max": max(v)} for k, v in groups.items()}}
    save(out / "summary.json", result)
    return result


grade = grade_case
