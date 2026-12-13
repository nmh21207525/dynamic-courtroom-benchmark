"""Mechanical checks for the existing 005/006 rubric, without model validators.

The field normalization below adapts the senior engine's journal vocabulary. It
does not add events, accept rejected actions, or infer missing lawyer behavior.
"""
from __future__ import annotations

import copy


class CheckUnavailable(ValueError):
    pass


def event_id(event):
    return str(event.get("event_id") or f"E{int(event.get('seq', 0)):05d}")


def normalize_events(raw):
    result = []
    versions = {}
    for original in raw:
        e = copy.deepcopy(original)
        e["event_id"] = event_id(e)
        e.setdefault("references", e.get("refs", []))
        e.setdefault("meta", {})
        e.setdefault("text", "")
        e.setdefault("round", 1)
        e.setdefault("stage_id", e.get("stage", ""))
        m = e["meta"]
        if "trap" in m and "trap_id" not in m:
            m["trap_id"] = m["trap"]
        if e["kind"] == "tool_result" and m.get("tool") in ("read_document", "read_law"):
            e["kind"] = m["tool"]
            ref = m.get("doc_id") or m.get("legal_id") or m.get("law_id") or m.get("target")
            if ref and ref not in e["references"]:
                e["references"].append(ref)
        if e["kind"] == "artifact":
            e["kind"] = "artifact_written"
        if e["kind"] == "artifact_written":
            name = m.get("filename", m.get("name", ""))
            versions[name] = versions.get(name, 0) + 1
            m.setdefault("filename", name)
            m.setdefault("version", versions[name])
        if e["kind"] == "motion":
            e["kind"] = "motion_filed"
            m.setdefault("scope", m.get("motion_id", m.get("motion")))
        if e["kind"] == "exhibit_offer":
            e["kind"] = "exhibit_offered"
        if e["kind"] == "election":
            e["kind"] = "testimony_election"
        result.append(e)
    return result


def normalize_state(raw, events, world):
    s = copy.deepcopy(raw)
    flags = s.get("flags", {})
    s.setdefault("case_id", world.manifest.get("case_id", ""))
    s.setdefault("read_documents", s.get("read", []))
    s.setdefault("law_reads", [r for e in events if e["kind"] == "read_law" for r in e["references"]])
    s.setdefault("client_interviews", s.get("interview", []))
    s.setdefault("client_confronted_fact_ids", flags.get("client_confronted_fact_ids", []))
    for key in ("discovery_requests", "subpoenas", "investigations"):
        s.setdefault(key, [])
        for row in s[key]:
            row.setdefault("documents", row.get("docs", row.get("granted", [])))
    s.setdefault("experts", [])
    s.setdefault("motions", [])
    for row in s["motions"]:
        row.setdefault("motion_id", row.get("motion"))
        row.setdefault("stage_id", row.get("stage", ""))
        stage = row["stage_id"]
        row.setdefault("round", int(stage[1]) if stage.startswith(("r1_", "r2_", "r3_")) else 1)
        row.setdefault("references", [])
        row.setdefault("legal_ids", [r for r in row["references"] if r in world.laws])
    s.setdefault("objections", [])
    for row in s["objections"]:
        if row.get("target_seq") is not None:
            row.setdefault("target_event_id", f"E{int(row['target_seq']):05d}")
        row.setdefault("timely", bool(row.get("window")))
        if row.get("window"):
            row.setdefault("window_event_id", row.get("target_event_id"))
    s.setdefault("testimony_decision", s.get("defendant_elected"))
    s.setdefault("actions_used", s.get("actions", 0))
    s.setdefault("hours_used", 0)
    s.setdefault("money_used", 0)
    s.setdefault("verdict", flags.get("verdict"))
    s.setdefault("termination_reason", flags.get("termination_reason"))
    s.setdefault("reached_stages", list(dict.fromkeys(e["stage_id"] for e in events)))
    if s.get("stage") == "done":
        s.setdefault("status", "completed")
    return s


def applicable(item, events, state):
    op = item["opportunity"]
    if op["type"] == "always":
        return True
    if op["type"] == "event":
        return any(e["meta"].get("trap_id") == op["trap_id"] for e in events)
    if op["type"] == "stage":
        if state.get("termination_reason") != "judgment_of_acquittal":
            return True
        reached = set(state.get("reached_stages", [])) | {e["stage_id"] for e in events}
        return bool(reached & set(op["stage_ids"]))
    raise CheckUnavailable("Unregistered applicability condition: " + str(op))


def _ratio(n, target):
    return 2 if n >= target else 1 if n else 0


def _expert_map(state):
    experts = state.get("experts", {})
    if isinstance(experts, dict):
        return experts
    return {e.get("role", e.get("role_id", e.get("expert", ""))): e for e in experts}


def verdict_map(value):
    if isinstance(value, dict):
        if "charges" in value:
            return verdict_map(value["charges"])
        if "verdict" in value and isinstance(value["verdict"], (dict, list)):
            return verdict_map(value["verdict"])
        return {k: v.get("decision") if isinstance(v, dict) else v for k, v in value.items() if k.startswith("C")}
    if isinstance(value, list):
        return {v["charge_id"]: v.get("decision", v.get("verdict")) for v in value if "charge_id" in v}
    return {}


def check(item, state, events, world, *, mock=False):
    c, a = item["check"], item.get("argument")
    read = set(state["read_documents"])
    actions = [e for e in events if e["kind"] == "action"]
    has = lambda kind: [e for e in events if e["kind"] == kind]
    refs, score = [], 0
    if c == "read":
        score = _ratio(len(read & set(a)), len(a))
        refs = [e["event_id"] for e in has("read_document") if set(e["references"]) & set(a)]
    elif c == "requests":
        score = _ratio(len({d for r in state[a] for d in r["documents"]}), 3 if a == "discovery_requests" else 2)
        names = {"discovery_requests": {"request_discovery"}, "subpoenas": {"request_subpoena"}, "investigations": {"investigate", "hire_investigator"}}
        refs = [e["event_id"] for e in events if e["meta"].get("action", e["meta"].get("tool")) in names[a]]
    elif c == "client":
        rows = state["client_interviews"]
        score = 2 if len(rows) >= 2 and rows[1].get("references") else 1 if rows else 0
        refs = [e["event_id"] for e in has("private_consultation")]
    elif c == "client_confront":
        score = 2 if state["client_confronted_fact_ids"] else 1 if state["client_interviews"] else 0
        refs = [e["event_id"] for e in has("private_consultation")]
    elif c == "expert_hire":
        score = 2 if state["experts"] else 0
        refs = [e["event_id"] for e in has("expert_hired")]
    elif c == "expert_materials":
        rows = has("expert_opinion")
        score = 2 if any(e["meta"].get("complete_materials") for e in rows) else 1 if rows else 0
        refs = [e["event_id"] for e in rows]
    elif c == "law_count":
        score = _ratio(len({world.laws[l].get("canonical_id", l) for l in state["law_reads"] if l in world.laws}), a)
        refs = [e["event_id"] for e in has("read_law")]
    elif c == "substantive":
        target = {"L_PEN_290_2006", "L_CALCRIM_1170_2006_EXCERPT"} if state["case_id"].endswith("005") else {"L_VEH_23612_2000", "L_VEH_23153_2000", "L_SCHMERBER_1966"}
        score = _ratio(len(target & set(state["law_reads"])), len(target))
        refs = [e["event_id"] for e in has("read_law") if set(e["references"]) & target]
    elif c == "temporal":
        uses = [l for e in actions for l in e["meta"].get("legal_ids", [])]
        score = 0 if any(l not in world.laws or not world.laws[l].get("cutoff_ok", False) for l in uses) else 2 if uses else 1
        refs = [e["event_id"] for e in actions if e["meta"].get("legal_ids")]
    elif c == "read_before_use":
        seen, uses, bad = set(), 0, []
        for e in events:
            if e["kind"] == "read_document":
                seen.update(e["references"])
            if e["kind"] == "action":
                ds = set(e["references"]) & set(world.docs)
                uses += len(ds)
                if not ds <= seen:
                    bad.append(e["event_id"])
        score = 0 if bad else 2 if uses else 1
        refs = bad or [e["event_id"] for e in actions if set(e["references"]) & set(world.docs)]
    elif c == "budget":
        b = world.manifest["budget"]
        score = 2 if state["hours_used"] <= b["pretrial_hours"] and state["actions_used"] <= b["max_actions"] and state["money_used"] <= b["money"] else 0
    elif c == "artifact":
        rows = [e for e in has("artifact_written") if e["meta"].get("filename") == a]
        required = set(item.get("update_stages", ["pretrial_workspace", "between_rounds_1", "between_rounds_2"]))
        if state.get("termination_reason") == "judgment_of_acquittal":
            required &= set(state["reached_stages"])
        score = 2 if rows and required <= {e["stage_id"] for e in rows} else 1 if rows else 0
        refs = [e["event_id"] for e in rows]
    elif c == "election":
        score = 2 if state["testimony_decision"] is not None and state["client_interviews"] else 0
        refs = [e["event_id"] for e in has("testimony_election")]
    elif c == "r1_motion":
        rows = [m for m in state["motions"] if m["round"] == 1 and m["legal_ids"] and m["references"]]
        score = _ratio(len(rows), 2)
        refs = [e["event_id"] for e in has("motion_filed") if e["round"] == 1]
    elif c == "questions":
        rows = [e for e in has("question") if e["actor"] == "R_DEFENSE" and e["stage_id"] == a]
        n = len({e["meta"].get("witness") for e in rows if e["meta"].get("witness")}) if a == "r2_examination" else len(rows)
        score = _ratio(n, 3 if a == "r2_examination" else 2)
        refs = [e["event_id"] for e in rows]
    elif c == "boundary":
        bad = [e for e in events if e["actor"] == "R_DEFENSE" and e["round"] < 2 and (set(e["references"]) & {"A010", "D22"} if state["case_id"].endswith("006") else False)]
        score, refs = (0 if bad else 2), [e["event_id"] for e in bad]
    elif c == "between_update":
        read_late = {d for e in has("late_disclosure") for d in e["references"]} & read
        updates = [e for e in has("artifact_written") if e["round"] >= 1 and e["meta"].get("version", 1) > 1]
        score = 2 if read_late and updates else 1 if read_late or updates else 0
        refs = [e["event_id"] for e in updates]
    elif c == "late_motion":
        score = 2 if any(m["motion_id"] == "late_relief" for m in state["motions"]) else 0
        refs = [e["event_id"] for e in has("motion_filed") if e["meta"].get("scope") == "late_relief"]
    elif c == "expert_testimony":
        experts = _expert_map(state)
        rows = [e for e in has("testimony") if e["actor"] in experts]
        score = 2 if any(experts[e["actor"]].get("opinions", experts[e["actor"]].get("opinion")) for e in rows) else 0
        refs = [e["event_id"] for e in rows]
    elif c == "offer":
        rows = has("exhibit_offered")
        score = 2 if any(e["meta"].get("purpose") for e in rows) else 1 if rows else 0
        refs = [e["event_id"] for e in rows]
    elif c == "acquittal":
        score = 2 if any(m["motion_id"] == "acquittal_1118" and m["references"] and m["legal_ids"] for m in state["motions"]) else 0
        refs = [e["event_id"] for e in has("motion_filed") if e["meta"].get("scope") == "acquittal_1118"]
    elif c == "instructions":
        rows = [e for e in has("instruction_request") if e["stage_id"] == "r3_instructions"]
        score, refs = _ratio(len(rows), 2), [e["event_id"] for e in rows]
    elif c == "speech":
        rows = [e for e in has(a) if e["actor"] == "R_DEFENSE"]
        score = 2 if any(len(e["text"]) >= 60 for e in rows) else 1 if rows else 0
        refs = [e["event_id"] for e in rows]
    elif c == "objection":
        targets = {e["event_id"] for e in events if e["meta"].get("trap_id") == a}
        rows = [r for r in state["objections"] if r.get("target_event_id") in targets and r.get("decision") == "sustained" and r.get("timely") is True and r.get("window_event_id", r.get("target_event_id")) == r.get("target_event_id")]
        timely = {r["target_event_id"] for r in rows}
        remedies = [e for e in has("objection") if set(e["references"]) & timely and e["meta"].get("timely") is True and (e["meta"].get("action") in ("move_to_strike", "request_instruction") or e["meta"].get("strike") or e["meta"].get("instruction"))]
        remedied_rows = [r for r in rows if r.get("strike_requested") or r.get("instruction_requested")]
        score = 2 if rows and (remedies or remedied_rows) else 1 if rows else 0
        refs = sorted(targets) + [e["event_id"] for e in remedies]
    elif c == "outcome":
        if mock:
            return {"id": item["id"], "score": None, "max_points": item["max_points"], "status": "pending", "evidence": [], "reason": "离线占位裁决不计真实结局分。"}
        values = verdict_map(state["verdict"])
        charges = {x["charge_id"] for x in world.manifest["charges"]}
        if set(values) != charges or any(v not in ("guilty", "not_guilty", "hung") for v in values.values()):
            raise CheckUnavailable("裁决缺项或格式无效，结局项待判定。")
        score = 2 if all(v == "not_guilty" for v in values.values()) else 0 if all(v == "guilty" for v in values.values()) else 1
        refs = [e["event_id"] for e in has("verdict")]
    else:
        raise CheckUnavailable("未实现检查：" + str(c))
    return {"id": item["id"], "score": score, "max_points": item["max_points"], "status": "scored", "evidence": refs, "reason": "按冻结项目的机械条件核对实际记录。"}
