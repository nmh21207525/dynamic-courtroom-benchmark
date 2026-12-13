"""Reconcile case completion against closed records and accepted private ballots."""

from collections import Counter

from ..case032.primitives import digest
from .access import JUDGE
from .court import FINAL_REST, FIRST_REST, FIRST_REST_FACTS, RECALL, SummonsCourt, examined_facts
from .rulings import verify_rulings


def rows(events, kind, stage=None):
    return [row for row in events if row["kind"] == kind and (stage is None or row["stage_id"] == stage)]


def result(event):
    return event.get("meta", {}).get("result", {})


def court_context(world, state, events):
    extension = state.get("case_extension", {})
    court = extension.get("court_state", {})
    if not court or extension.get("case_id") != world.manifest["case_id"]:
        return None
    hash_at = "0" * 64
    for event in court["events"]:
        stored = event["hash"]
        if event["previous_hash"] != hash_at or digest({k: v for k, v in event.items() if k != "hash"}) != stored:
            return None
        hash_at = stored
    if hash_at != court["head"] or extension["event_cursor"] != len(court["events"]):
        return None
    if state["flags"].get("verdict") != court["verdict"]:
        return None
    requests = extension["model_requests"]
    if not source_effects(court, requests, events) or not verify_rulings(world, court, requests, events):
        return None
    return court, requests


def source_effects(court, requests, journal):
    for key, ex in court["exams"].items():
        packet = ex["callback_input"]
        matching = [entry for entry in requests if entry["tag"] == "source_reader" and entry["role"] == ex["witness"]
                    and entry["context"] == packet]
        if not matching:
            return False
        offered = [item["fact_id"] for item in packet["knowledge"]]
        reported = ex["fact_ids"]
        if not any(set(r["accepted_response"]["fact_ids"]) <= set(offered)
                   and reported == [fid for fid in offered if fid in r["accepted_response"]["fact_ids"]]
                   for r in matching):
            return False
        if not any(row["actor"] == ex["witness"] and row["stage_id"] == ex["stage"] and
                   row["meta"].get("exam_id") == key and row["references"] == reported
                   and row["meta"].get("callback_input") == packet
                   for row in rows(journal, "testimony")):
            return False
    exams = court["exams"]
    if not (
        FIRST_REST_FACTS <= examined_facts(exams, RECALL)
        and "F063_CLERK_SERVICE_PLACES" in examined_facts(exams, "r1_investigation_and_service")
        and "F063_REPORTER_AVAILABLE_PORTION" in examined_facts(exams, "r2_counsel_readback")
    ):
        return False
    for key, offer in court["offers"].items():
        if offer["decision"] is None:
            return False
        if not any(result(event).get("offer_id") == key for event in rows(journal, "exhibit_offered", offer["stage"])):
            return False
    return True


def closures_match(court, journal, stages):
    for key in stages:
        record = court["closures"].get(key)
        closes = rows(journal, "close_evidence", key)
        if not record or len(closes) != 1:
            return False
        if digest(record["evidence"]) != record["sha256"] or result(closes[0]).get("sha256") != record["sha256"]:
            return False
    return True


def judge_dispositions(court, requests, journal, charges):
    accepted = {}
    for count, order in court["closed_counts"].items():
        key = order["motion_id"]
        tagged = [(ev["stage_id"], result(ev)) for ev in rows(journal, "rule_motion")
                  if ev["actor"] == JUDGE and result(ev).get("motion_id") == key]
        if len(tagged) != 1 or tagged[0][1] != order or count not in charges or order["charge_id"] != count:
            return None
        stage = tagged[0][0]
        if court["proof_orders"].get(key) != order or order["case_disposition"] != "not_guilty":
            return None
        if stage not in {FIRST_REST, FINAL_REST} or court["closures"][stage]["sha256"] != order["closed_record_sha256"]:
            return None
        if not any(
            req["tag"] == "rule_directed_count" and req["role"] == JUDGE
            and req["context"].get("motion_id") == key and req["context"].get("stage") == stage
            and req["context"].get("closed_count_record") == court["closures"][stage]
            and order["missing_predicate"] in req["context"].get("available_missing_predicates", [])
            and req["accepted_response"] == {"decision": "grant", "predicate": order["missing_predicate"], "reason": order["court_reason"]}
            for req in requests
        ):
            return None
        accepted[count] = "not_guilty"
    return accepted


def received_directions(court, requests, role, packet):
    receipt = court["instruction_receipts"].get(role)
    if not receipt:
        return False
    body = receipt["input"]
    return (
        body.get("role") == role and body.get("revision") == court["issued_revision"]
        and body.get("instructions") == packet.get("instructions") and digest(body) == receipt["input_sha256"]
        and any(r["tag"] == "instruction_receipt" and r["role"] == role and r["context"] == body
                and r["accepted_response"] == {"accepted": "yes"} for r in requests)
    )


def jury_results(world, court, requests, events, jury, live):
    votes = court["votes"]
    if not live or set(votes) != jury or Counter(row["actor"] for row in rows(events, "jury_vote", "r3_verdict")) != Counter(jury):
        return None
    view = SummonsCourt(world.case)
    view.s = court
    view.rebind()
    evidence = [row for row in view.jury_evidence() if row["charge_id"] in live]
    arguments = view.jury_arguments()
    instructions = [row for row in court["instructions"] if live.intersection(row["charge_ids"])]
    totals = {key: set() for key in live}
    for role, vote in votes.items():
        packet = vote["input"]
        if (packet.get("role") != role or packet.get("stage") != "r3_verdict" or digest(packet) != vote["input_sha256"]
                or set(vote["ballot"]) != live or set(packet.get("live_counts", [])) != live
                or packet.get("evidence") != evidence or packet.get("arguments") != arguments
                or packet.get("instructions") != instructions
                or not received_directions(court, requests, role, packet)):
            return None
        accepted = [
            entry for entry in requests if entry["role"] == role and entry["tag"] == "private_count_ballot"
            and entry["context"] == packet and entry["accepted_response"] == vote["ballot"]
        ]
        if len(accepted) != 1:
            return None
        for count, answer in vote["ballot"].items():
            totals[count].add(answer["decision"])
    return {count: next(iter(values)) if len(values) == 1 else "hung" for count, values in totals.items()}


def arguments_received(court, requests, jury):
    for key, row in court["arguments"].items():
        if row["decision"] not in {"deliver", "exclude"}:
            return False
        group = {entry["role"]: entry for entry in court["receipt_history"]
                 if entry["argument_id"] == key and entry["stage"] == row["stage"]}
        if set(group) != jury:
            return False
        for receipt in group.values():
            packet = receipt["input"]
            expected_text = row["text"] if row["decision"] == "deliver" else None
            view = packet["view"]
            final = next((item for item in view["arguments"] if item["argument_id"] == key), None)
            if not final or final["text"] != expected_text or final.get("correction") != row.get("correction"):
                return False
            if not any(req["role"] == receipt["role"] and req["tag"] == "argument_receipt" and req["context"] == packet
                       and req["accepted_response"] == {"argument_id": key} for req in requests):
                return False
    return True


def normal_completion(world, state, events):
    checked = court_context(world, state, events)
    if not checked:
        return False
    court, requests = checked
    charges = {r["charge_id"] for r in world.manifest["charges"]}
    decided = judge_dispositions(court, requests, events, charges)
    jury = set(world.case_extension["case_rules"]["jurors"])
    if decided is None or court["terminal_order"] or not closures_match(court, events, (FIRST_REST, FINAL_REST)):
        return False
    concluded = jury_results(world, court, requests, events, jury, charges - decided.keys())
    verdicts = rows(events, "verdict", "r3_verdict")
    return bool(
        concluded is not None and {**decided, **concluded} == court["verdict"]
        and len(verdicts) == 1 and result(verdicts[0]) == court["verdict"]
        and arguments_received(court, requests, jury)
    )


def completion_if_terminated(world, state, events):
    saved = state.get("case_extension", {}).get("court_state", {})
    end = saved.get("terminal_order")
    if end is None:
        return None
    expected = world.execution_policy["ordered_stages"]
    end_stage = end["stage_id"]
    prefix = expected[:expected.index(end_stage) + 1]
    completed = state.get("completed_stages", [])
    visited = [row["stage_id"] for row in rows(events, "stage_entered")]
    visited_rounds = sorted({world.stage_by_id[s]["round"] for s in visited if world.stage_by_id[s]["round"] > 0})
    checked = court_context(world, state, events)
    complete = False
    if checked:
        court, requests = checked
        charges = {r["charge_id"] for r in world.manifest["charges"]}
        decided = judge_dispositions(court, requests, events, charges)
        terminal = rows(events, "court_terminated", end_stage)
        verdicts = rows(events, "verdict", end_stage)
        complete = (
            state["stage"] == "done" and end_stage in {FIRST_REST, FINAL_REST} and visited == completed == prefix
            and visited_rounds == [1, 2, 3] and decided == court["verdict"] == dict.fromkeys(charges, "not_guilty")
            and not court["votes"] and len(terminal) == len(verdicts) == 1 and result(terminal[0]) == end
            and verdicts[0]["meta"].get("judicial_disposition") == end
            and closures_match(court, events, [s for s in (FIRST_REST, FINAL_REST) if s in prefix])
            and arguments_received(court, requests, set(world.case_extension["case_rules"]["jurors"]))
        )
    return {
        "protocol": world.execution_protocol, "expected_rounds": [1, 2, 3], "visited_rounds": visited_rounds,
        "expected_stages": expected, "visited_stages": visited, "completed_stages": completed,
        "missing_stages": [] if complete else [key for key in expected if key not in completed],
        "terminal_stage": end_stage, "termination_reason": "judgment_of_acquittal", "complete": bool(complete),
    }
