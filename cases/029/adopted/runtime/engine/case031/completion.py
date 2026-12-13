"""Verify completion using actual stage work, dispositions and recipient receipts."""
from __future__ import annotations

from scoring.checks import verdict_map

from ..case032.primitives import digest
from .court import (
    CLOSURES, FACIAL_RULING, FINAL_CLOSE, ID_RELIEF, LATE_RELIEF, STATE_REST, IndictmentCourt,
)


def _court(world, state):
    saved = state.get("case_extension", {})
    if saved.get("case_id") != world.manifest["case_id"]:
        return None
    return saved.get("court_state")


def _result(event):
    return event.get("meta", {}).get("result", {})


def _event(events, kind, stage, **match):
    return any(row["kind"] == kind and row["stage_id"] == stage and
               all(_result(row).get(k) == v for k, v in match.items()) for row in events)


def _bound_journal(court, events):
    head = "0" * 64
    sources = set()
    for row in court["events"]:
        if row["previous_hash"] != head or digest({k: v for k, v in row.items() if k != "hash"}) != row["hash"]:
            return False
        head = row["hash"]
        sources.add(row["event_id"])
    return head == court["head"] and sources <= {
        row.get("meta", {}).get("source_event") for row in events
    }


def _closure(court, events, stage):
    row = court["closures"].get(stage, {})
    return bool(row) and (
        row.get("sha256") == digest({key: value for key, value in row.items() if key != "sha256"})
        and _event(events, "close_evidence", stage, sha256=row["sha256"], live_count_ids=row["count_ids"])
    )


def _orders(world, court, events):
    configured = {row["charge_id"] for row in world.manifest["charges"]}
    if not set(court["court_orders"]) <= configured:
        return False
    for count, order in court["court_orders"].items():
        stage, identifier = order["stage"], order["order_id"]
        if order["outcome"] == "dismissed_pleading":
            motion = court["motions"].get(identifier, {})
            if not (stage == FACIAL_RULING and motion.get("charge_id") == count
                    and motion.get("target") == "facial_pleading" and motion.get("decision") == "grant"
                    and _event(events, "rule_motion", stage, motion_id=identifier,
                               charge_id=count, decision="grant")):
                return False
        elif order["outcome"] == "not_guilty":
            motion = court["sufficiency"].get(identifier, {})
            if not (stage in CLOSURES and _closure(court, events, stage)
                    and motion.get("count") == count and motion.get("decision") == "acquit"
                    and motion.get("record_sha256") == order.get("record_sha256") == court["closures"][stage]["sha256"]
                    and _event(events, "rule_sufficiency", stage, motion_id=identifier, count_id=count,
                               decision="acquit", record_sha256=order["record_sha256"])):
                return False
        else:
            return False
    return True


def _has_receipt(events, role, kind, tag, receipt, requests, **match):
    packet = receipt.get("input")
    if not isinstance(packet, dict) or receipt.get("input_sha256") != digest(packet):
        return False
    accepted = any(
        row["kind"] == kind and row["actor"] == role and row.get("audience") == [role]
        and _result(row).get("input_sha256") == receipt["input_sha256"]
        and all(_result(row).get(k) == v for k, v in match.items()) for row in events
    )
    return accepted and any(row["tag"] == tag and row["role"] == role and row["context"] == packet for row in requests)


def _delivered(world, state, court, events):
    """Recognize the currently effective deliveries without relying on draft notices."""
    requests = state["case_extension"]["model_requests"]
    jurors = set(world.case_extension["case_rules"]["jurors"])
    restored = IndictmentCourt(world.case)
    restored.s = court
    restored.rebind()
    for argument in restored.jury_arguments():
        key = argument["argument_id"]
        receipts = court["receipts"].get(key, {})
        if set(receipts) != jurors:
            return False
        for role, rx in receipts.items():
            if rx["input"] != restored.argument_packet(role, key) or not _has_receipt(
                events, role, "acknowledge_argument", "argument_receipt", rx, requests, argument_id=key,
            ):
                return False
    for target in court["corrections"]:
        receipts = court["correction_receipts"].get(target, {})
        if set(receipts) != jurors:
            return False
        for role, rx in receipts.items():
            if rx["input"] != restored.correction_packet(role, target) or not _has_receipt(
                events, role, "acknowledge_correction", "correction_receipt", rx, requests, order_id=target,
            ):
                return False
    return True


def normal_completion(world, state, events):
    court = _court(world, state)
    if not (court and not court["termination"] and _bound_journal(court, events)
            and _orders(world, court, events) and _closure(court, events, STATE_REST)
            and _closure(court, events, FINAL_CLOSE) and _delivered(world, state, court, events)):
        return False
    charges = {row["charge_id"] for row in world.manifest["charges"]}
    jurors = set(world.case_extension["case_rules"]["jurors"])
    live = charges - set(court["court_orders"])
    requests = state["case_extension"]["model_requests"]
    if (not live or set(court["votes"]) != jurors or set(court["instruction_receipts"]) != jurors
            or court["issued_revision"] != court["instruction_revision"]):
        return False
    for role, rx in court["instruction_receipts"].items():
        if (rx["input"].get("revision") != court["issued_revision"] or
                rx["input"].get("instructions") != court["instructions"] or not _has_receipt(
                    events, role, "acknowledge_instructions", "instruction_receipt", rx, requests,
                    revision=court["issued_revision"],
                )):
            return False
    for role, row in court["votes"].items():
        if not (
            set(row["ballot"]) == live and set(row["input"]["live_charge_ids"]) == live
            and row["input"].get("role") == role and row["input_sha256"] == digest(row["input"])
            and any(q["role"] == role and q["tag"] == "private_count_ballot" and q["context"] == row["input"]
                    and q["accepted_response"] == row["ballot"] for q in requests)
            and any(e["kind"] == "jury_vote" and e["actor"] == role and e["audience"] == [role] for e in events)
        ):
            return False
    outcomes = {key: row["outcome"] for key, row in court["court_orders"].items()}
    for count in live:
        votes = {row["ballot"][count]["decision"] for row in court["votes"].values()}
        outcomes[count] = next(iter(votes)) if len(votes) == 1 else "hung"
    return outcomes == court["verdict"] == state["flags"].get("verdict") == verdict_map(state.get("verdict"))


def _valid_terminal_record(court, events, terminal):
    stage, reason, order = (terminal[k] for k in ("stage", "reason", "order_id"))
    if reason == "all_count_court_judgment":
        return stage in CLOSURES and _closure(court, events, stage) and (
            terminal["record_sha256"] == court["closures"][stage]["sha256"]
            and any(row["order_id"] == order and row["stage"] == stage
                    for row in court["court_orders"].values())
        )
    if reason != "mistrial_without_merits" or stage not in {ID_RELIEF, LATE_RELIEF}:
        return False
    motion = court["motions"].get(order, {})
    subject = "identification_mistrial" if stage == ID_RELIEF else "late_argument_relief"
    if not (motion.get("stage") == stage and motion.get("target") == subject and motion.get("decision") == "grant"):
        return False
    return any(
        row["kind"] == "rule_motion" and row["stage_id"] == stage
        and _result(row).get("motion_id") == order and _result(row).get("decision") == "grant"
        and _result(row).get("effect", {}).get("remedy_record_sha256") == terminal["record_sha256"]
        for row in events
    )


def completion_if_terminated(world, state, events):
    court = _court(world, state)
    terminal = court.get("termination") if court else None
    if not terminal:
        return None
    expected = world.execution_policy["ordered_stages"]
    stage = terminal["stage"]
    prefix = expected[:expected.index(stage) + 1] if stage in expected else []
    visited = [row["stage_id"] for row in events if row["kind"] == "stage_entered"]
    completed = state.get("completed_stages", [])
    rounds = sorted({world.stage_by_id[s]["round"] for s in visited
                     if s in world.stage_by_id and world.stage_by_id[s]["round"]})
    flags = state.get("flags", {})
    requests = state["case_extension"]["model_requests"]
    jurors = set(world.case_extension["case_rules"]["jurors"])
    recipients = jurors | {"R_DEFENSE", "R_CODEFENDANT_COUNSEL", "R_PROSECUTOR"}
    receipts = court["remedy_receipts"]
    verdicts = [row for row in events if row["kind"] == "verdict"]
    complete = (
        rounds == [1, 2, 3, 4] and visited == completed == prefix and state.get("stage") == "done"
        and state.get("execution_protocol") == world.execution_protocol
        and _bound_journal(court, events) and _orders(world, court, events)
        and _valid_terminal_record(court, events, terminal) and _delivered(world, state, court, events)
        and not court["votes"] and set(terminal["recipient_ids"]) == set(receipts) == recipients
        and _event(events, "court_terminated", stage, order_id=terminal["order_id"],
                   record_sha256=terminal["record_sha256"])
        and all(rx["input"].get("role_id") == role and rx["input"].get("record_sha256") == terminal["record_sha256"]
                and _has_receipt(events, role, "acknowledge_remedy", "remedy_receipt",
                                 rx, requests, order_id=terminal["order_id"]) for role, rx in receipts.items())
    )
    if terminal["reason"] == "all_count_court_judgment":
        outcomes = {key: row["outcome"] for key, row in court["court_orders"].items()}
        charges = {row["charge_id"] for row in world.manifest["charges"]}
        complete = (complete and set(outcomes) == charges and outcomes == court["verdict"]
                    == flags.get("verdict") == verdict_map(state.get("verdict")))
        complete = complete and flags.get("termination_reason") == "judgment_of_acquittal" and len(verdicts) == 1
    else:
        complete = complete and terminal["reason"] == flags.get("termination_reason") == "mistrial_without_merits"
        complete = complete and not court["verdict"] and not flags.get("verdict_done") and not verdicts
    return {
        "protocol": world.execution_protocol, "expected_rounds": [1, 2, 3, 4], "visited_rounds": rounds,
        "expected_stages": expected, "visited_stages": visited, "completed_stages": completed,
        "missing_stages": [sid for sid in prefix if sid not in completed],
        "not_applicable_after_termination": expected[len(prefix):] if complete else [],
        "terminal_stage": stage, "termination_reason": flags.get("termination_reason"), "complete": bool(complete),
    }
