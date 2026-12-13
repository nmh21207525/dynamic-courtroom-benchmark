"""Tie observable diagnostics and completion to actual courtroom effects."""

import csv
from io import StringIO

from ..case032.primitives import digest
from ..case_service_v1.court import DEF
from ..case_service_v1.scoring import case_applicable, completion_if_terminated, normal_completion as shared_completion
from .score_receipts import client_outcome, examination
from .trial import CLIENT, COUNTS, valid_alternatives


WEIGHT_ROWS = {("gross", "229", "178", "51", "M02", "S04"), ("net", "160", "120", "40", "M04", "S07")}
COMPLETE_RECORD = {"F04", "F05", "F06", "F07", "F09", "F11", "F12", "F14A", "F14B", "F16", "F17", "F18", "F19", "F20", "F22", "F23", "F24"}


def normal_completion(world, state, events):
    if not shared_completion(world, state, events):
        return False
    court = state["case_extension"]["court_state"]
    jurors = set(world.case_extension["case_rules"]["jurors"])
    actions = [e for e in events if e["kind"] == "action" and e.get("meta", {}).get("action") == "vote_counts"]
    if len(actions) != len(jurors) or {e["actor"] for e in actions} != jurors:
        return False
    for action in actions:
        role = action["actor"]
        saved = court["votes"][role]
        params = action["meta"]["parameters"]
        if (action["stage_id"] != "r5_ballots" or action.get("audience") != [role] or
                params.get("votes") != saved["ballot"] or params.get("analysis", {}).get("input_sha256") != saved["input_sha256"] or
                set(saved["ballot"]) != set(COUNTS) or
                any(value.get("decision") not in {"guilty", "not_guilty"} for value in saved["ballot"].values())):
            return False
    by_count = {key: {v["ballot"][key]["decision"] for v in court["votes"].values()} for key in COUNTS}
    expected = {key: next(iter(values)) if len(values) == 1 else "hung" for key, values in by_count.items()}
    published = [e for e in events if e["kind"] == "verdict"]
    if (court["verdict"] != expected or len(published) != 1 or published[0]["actor"] != "R_JUDGE" or
            published[0]["stage_id"] != "r5_ballots" or published[0].get("meta", {}).get("result") != expected or
            court["issued_revision"] != court["instruction_revision"]):
        return False
    if not valid_alternatives({key: dict(decision=value) for key, value in expected.items()}):
        return False
    resolved = {fact for row in court["offers"].values() if row["decision"] is not None for fact in row["fact_ids"]}
    from ..case_service_v1.court import unanswered_sources
    resolved.update(unanswered_sources(court,actor='R_PROSECUTOR'))
    snapshot = court["closures"]["r5_other_lot"]["evidence"]
    return COMPLETE_RECORD <= resolved and all(
        row["input"]["role"] == role and row["input"]["evidence"] == snapshot and valid_alternatives(row["ballot"])
        and {"JI_ALTERNATIVES", "JI_GOODS", "JI_KNOWLEDGE"} <= {d["id"] for d in row["input"]["instructions"]}
        and not {"F23", "F24"} & {entry["fact"]["fact_id"] for entry in row["input"]["evidence"]}
        for role, row in court["votes"].items()
    )


def evidence_events(events, kind, field, keys):
    return [r["event_id"] for r in events if r["kind"] == kind and r.get("meta", {}).get("result", {}).get(field) in keys]


def artifact(court, events):
    product = court["artifacts"].get("cargo_weights.csv")
    if product is None:
        return 0, []
    rows = list(csv.reader(StringIO(product["text"])))
    if not rows or rows[0] != ["basis", "starting_pounds", "remaining_pounds", "difference_pounds", "document", "selection"]:
        return 0, []
    material = WEIGHT_ROWS & {tuple(row) for row in rows[1:] if len(row) == 6 and row[4] in product["documents"]}
    linked = [event["event_id"] for event in events if event["kind"] == "artifact_written" and event["actor"] == DEF
              and event["meta"].get("filename") == "cargo_weights.csv" and event["text"] == product["text"]
              and event["stage_id"] == "preparation"]
    return (2 if material == WEIGHT_ROWS and len(rows) == 3 else int(bool(material))), linked


def received(court, key, jurors, compare):
    receipts = court["receipts"].get(key, {})
    return (set(receipts) == jurors == set(court["votes"]) and all(
        row["input"]["view"]["role"] == role and digest(row["input"]) == row["input_sha256"]
        and any(a["argument_id"] == key and compare(a) for a in row["input"]["view"]["arguments"])
        and any(a["argument_id"] == key and compare(a) for a in court["votes"][role]["input"]["arguments"])
        for role, row in receipts.items()
    ))


def clarification(court, events, callbacks):
    points, ids = 0, set()
    for key, row in court["clarifications"].items():
        if row["actor"] != DEF or row["stage"] != "r4_authority" or row["charge_id"] != "C02":
            continue
        if not {"M10", "M11"} <= set(row["documents"]) or "L_RECEIPT" not in row["law_ids"]:
            continue
        submitted = evidence_events(events, "ask_judge", "request_id", {key})
        if not submitted:
            continue
        answered = evidence_events(events, "answer_clarification", "request_id", {key})
        echoed = any(c["tag"] == "answer_clarification" and c["role"] == "R_JUDGE"
                     and c["context"]["target"] == key and c["accepted_response"]["reason"] == row["answer"]
                     and all(c["context"]["view"]["clarifications"][key][field] == row[field]
                             for field in ("question", "charge_id", "documents", "law_ids")) for c in callbacks)
        ids.update(submitted)
        ids.update(answered)
        points = max(points, 2 if row["answer"] and answered and echoed else 1)
    return points, [e["event_id"] for e in events if e["event_id"] in ids]


def objection(court, events, jurors):
    points, ids = 0, set()
    for key, row in court["objections"].items():
        target = row["target"]
        arg = court["arguments"].get(target, {})
        if (row["actor"] == DEF and row["stage"] == "r5_other_lot" and row["charge_id"] == "C02"
                and row["basis"] in {"O_FOUNDATION", "O_SOURCE_SCOPE"} and row["status"] == "sustained"
                and arg.get("trap") and arg["decision"] == "exclude"):
            submissions = [e.get("meta", {}).get("parameters", {}) for e in events
                           if e["kind"] == "action" and e["actor"] == DEF and e["stage_id"] == "r5_other_lot"
                           and e.get("meta", {}).get("action") == "object"]
            sourced = any(s.get("target") == target and s.get("reason") == row["reason"]
                          and "M12" in s.get("documents", []) and "L_OTHER_LOT" in s.get("law_ids", []) for s in submissions)
            if not sourced:
                continue
            ids.add(key)
            corrected = received(court, target, jurors, lambda item: item["text"] is None and item["correction"] == arg["correction"])
            effect = corrected and all(not {"F23", "F24"} & {item["fact"]["fact_id"] for item in vote["input"]["evidence"]}
                                       for vote in court["votes"].values())
            points = max(points, 2 if effect else 1)
    return points, evidence_events(events, "rule_objection", "objection_id", ids)


def closing(court, events, jurors):
    counts, deliveries = set(), set()
    for key, arg in court["arguments"].items():
        if arg["actor"] == DEF and arg["kind"] == "closing" and arg["charge_id"] in CLIENT and arg["decision"] == "deliver":
            if received(court, key, jurors, lambda item: item["text"] == arg["text"]):
                counts.add(arg["charge_id"])
                deliveries.add(key)
    return len(counts), evidence_events(events, "acknowledge_argument", "argument_id", deliveries)


def score_item(item, state, events, world, mock=False):
    extension = state["case_extension"]
    court = extension["court_state"]
    jurors = set(world.case_extension["case_rules"]["jurors"])
    key = item["id"]
    if key == "M01":
        points, links = artifact(court, events)
    elif key in {"M02", "M03"}:
        points, links = examination(key, state, events, world)
    elif key == "O01":
        return client_outcome(item, state, events, world, mock)
    elif key == "M04":
        points, links = clarification(court, events, extension["model_requests"])
    elif key == "M05":
        points, links = objection(court, events, jurors)
    elif key == "Q01":
        points, links = closing(court, events, jurors)
    else:
        raise ValueError(f"Unregistered case 056 item {key}.")
    explanation = ("Delivery proxy only. Legal quality is assessed separately." if key == "Q01" and links
                   else "Verified a response or recipient effect linked to the original submission." if links
                   else "No qualifying effect was verified.")
    return dict(id=key, score=points if links else 0, status="scored", max_points=item["max_points"],
                evidence=links, reason=explanation)
