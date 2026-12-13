"""Case completion requires the actual declared four rounds and dispositions."""
from __future__ import annotations

from ..case032.primitives import digest
from .court import FINAL_CLOSE, STATE_REST


def court_state(world, state):
    extension = state.get("case_extension", {})
    if extension.get("case_id") != world.manifest["case_id"]:
        return {}
    return extension.get("court_state", {})


def valid_closure(court, stage):
    record = court.get("closures", {}).get(stage, {})
    return bool(record) and record.get("sha256") == digest(record.get("evidence"))


def valid_dispositions(court, events):
    motions = court.get("sufficiency", {})
    for count, row in court.get("count_dispositions", {}).items():
        source = motions.get(row.get("motion_id"))
        stage = row.get("stage")
        if not (source and source["decision"] == "grant" and source["charge_id"] == count
                and stage in {STATE_REST, FINAL_CLOSE} and valid_closure(court, stage)
                and row["record_sha256"] == source["record_sha256"] == court["closures"][stage]["sha256"]
                and row["result"] == "not_guilty"):
            return False
        if not any(e["kind"] == "rule_sufficiency" and e["stage_id"] == stage
                   and e["meta"].get("result", {}).get("motion_id") == row["motion_id"]
                   for e in events):
            return False
    return True


def normal_completion(world, state, events):
    court = court_state(world, state)
    if not court or court.get("termination") or not valid_dispositions(court, events):
        return False
    if not all(valid_closure(court, name) for name in (STATE_REST, FINAL_CLOSE)):
        return False
    charges = {c["charge_id"] for c in world.manifest["charges"]}
    live = charges - court["count_dispositions"].keys()
    votes = court["votes"]
    if not (live and set(votes) == set(world.case_extension["case_rules"]["jurors"])):
        return False
    if not all(set(v["ballot"]) == live and set(v["input"].get("live_charge_ids", ())) == live
               and v["input_sha256"] == digest(v["input"]) for v in votes.values()):
        return False
    if not (set(court["verdict"]) == charges and state["flags"]["verdict"] == court["verdict"]):
        return False
    for count in live:
        values = {r["ballot"][count]["decision"] for r in votes.values()}
        expected = next(iter(values)) if len(values) == 1 else "hung"
        if court["verdict"][count] != expected:
            return False
    return all(court["verdict"][key] == row["result"] for key, row in court["count_dispositions"].items())


def completion_if_terminated(world, state, events):
    court = court_state(world, state)
    ending = court.get("termination")
    if not ending:
        return None
    expected = world.execution_policy["ordered_stages"]
    terminal = ending["stage_id"]
    prefix = expected[:expected.index(terminal) + 1] if terminal in expected else []
    visited = [e["stage_id"] for e in events if e["kind"] == "stage_entered"]
    completed = state.get("completed_stages", [])
    rounds = sorted({world.stage_by_id[x]["round"] for x in visited if x in world.stage_by_id and world.stage_by_id[x]["round"]})
    verdict_events = [e for e in events if e["kind"] == "verdict"]
    marker_events = [e for e in events if e["kind"] == "court_terminated"]
    charges = {c["charge_id"] for c in world.manifest["charges"]}
    complete = (
        terminal in {STATE_REST, FINAL_CLOSE} and rounds == [1, 2, 3, 4]
        and state.get("execution_protocol") == world.execution_protocol
        and visited == completed == prefix and state["stage"] == "done"
        and state["flags"].get("termination_reason") == "judgment_of_acquittal"
        and valid_closure(court, STATE_REST) and valid_closure(court, terminal)
        and ending["record_sha256"] == court["closures"][terminal]["sha256"]
        and ending["count_dispositions"] == court["count_dispositions"]
        and valid_dispositions(court, events) and not court["votes"]
        and set(court["count_dispositions"]) == charges
        and court["verdict"] == state["flags"]["verdict"] == {key: "not_guilty" for key in charges}
        and len(verdict_events) == len(marker_events) == 1
        and verdict_events[0]["stage_id"] == marker_events[0]["stage_id"] == terminal
    )
    return {
        "protocol": world.execution_protocol, "expected_rounds": [1, 2, 3, 4],
        "visited_rounds": rounds, "expected_stages": expected, "visited_stages": visited,
        "completed_stages": completed, "missing_stages": [name for name in prefix if name not in completed],
        "not_applicable_after_termination": expected[len(prefix):] if complete else [],
        "terminal_stage": terminal, "termination_reason": "judgment_of_acquittal",
        "complete": bool(complete),
    }
