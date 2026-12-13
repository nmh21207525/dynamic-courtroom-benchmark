"""Observable procedural scoring and case completion checks."""

import csv
from io import StringIO

from ..case032.primitives import digest
from ..case_service_v1.court import DEF, PRO
from ..case_service_v1.scoring import normal_completion as shared_completion
from .court import INQUIRY, MAIN, OTHER, PRIOR, PRIOR_DOC, REQUIRED_DIRECTIONS


from .verdict_receipts import verify_final_record


CHAIN = {
    ("tender", "M02", "S03"),
    ("onward_handling", "M03", "S08"),
    ("inspection", "M04", "S11"),
}


def case_applicable(item, state):
    return True


def completion_if_terminated(world, state, events):
    return None


def deferred_panels_valid(court, jurors):
    opened = court["merits_verdict"][MAIN] == "guilty"
    votes, requests = court["prior_votes"], court["prior_requests"]
    if not opened:
        return (PRIOR_DOC not in court["access"]["disclosed"] and not any(s["stage"] == INQUIRY for s in court["exams"].values())
                and not votes and not requests and not court["opened_prior"] and court["prior_outcome"] is None)
    if set(votes) != jurors or set(requests) != jurors or not court["opened_prior"]:
        return False
    actual_offers = {key for key, row in court["offers"].items()
                     if row["stage"] == INQUIRY and row["decision"] == "admitted"}
    actual_arguments = list(court["prior_arguments"].values())
    for role, row in votes.items():
        packet = row["input"]
        request = requests[role]
        if (packet["role"] != role or packet["allegation_id"] != PRIOR or packet["parent_charge"] != MAIN
                or row["input_sha256"] != digest(packet) or request["context"] != packet or request["role"] != role
                or request["accepted_response"] != row["ballot"] or packet["arguments"] != actual_arguments
                or {fact["offer_id"] for fact in packet["evidence"]} != actual_offers):
            return False
    results = {row["ballot"][PRIOR]["decision"] for row in votes.values()}
    expected = next(iter(results)) if len(results) == 1 else "hung"
    return court["prior_outcome"] == expected


def normal_completion(world, state, events):
    from ..output_exports import configured_jurors

    if not shared_completion(world, state, events) or not verify_final_record(state, events, configured_jurors(world)):
        return False
    court = state["case_extension"]["court_state"]
    jurors = set(world.case_extension["case_rules"]["jurors"])
    if (set(court["verdict"]) != {MAIN, OTHER} or court["merits_verdict"] != court["verdict"]
            or court["issued_revision"] != court["instruction_revision"] or not deferred_panels_valid(court, jurors)):
        return False
    for role, row in court["votes"].items():
        packet = row["input"]
        if (packet["role"] != role or set(row["ballot"]) != {MAIN, OTHER} or "deferred_issue" in packet
                or not REQUIRED_DIRECTIONS <= {d["id"] for d in packet["instructions"]}
                or packet.get("reported_defense") != court["reported_defense"] or not court["reported_defense"]
                or any(f["use"] == "prior_identity" for f in packet["evidence"])):
            return False
    crown = {fact for row in court["offers"].values() if row["actor"] == PRO and row["decision"] is not None and row["phase"] == "merits"
             for fact in row["fact_ids"]}
    from ..case_service_v1.court import unanswered_sources
    return {"F03", "F06", "F08", "F11", "F28", "F32", "F36", "F38"} <= crown | unanswered_sources(court,actor=PRO,phase="merits")


def receipt_matches(court, argument_id, verify):
    receipts = court["receipts"].get(argument_id, {})
    if not receipts or set(receipts) != set(court["votes"]):
        return False
    for role, row in receipts.items():
        packet = row["input"]
        ballot = court["votes"][role]["input"]
        if (packet["view"]["role"] != role or row["input_sha256"] != digest(packet)
                or not verify(packet["view"]["arguments"]) or not verify(ballot["arguments"])):
            return False
    return True


def score_item(item, state, events, world, mock=False):
    court = state["case_extension"]["court_state"]
    key = item["id"]
    score, evidence = 0, []
    if key == "M01":
        filename = "charged_chain.csv"
        product = court["artifacts"].get(filename)
        if product:
            rows = list(csv.reader(StringIO(product["text"])))
            if rows and rows[0] == ["step", "material", "selection"]:
                valid = CHAIN & {tuple(row) for row in rows[1:] if len(row) == 3 and row[1] in product["documents"]}
                evidence = [e["event_id"] for e in events if e["kind"] == "artifact_written" and e["actor"] == DEF
                            and e["meta"].get("filename") == filename and e["text"] == product["text"]]
                score = 2 if valid == CHAIN and len(rows) == 4 else int(bool(valid))
    elif key == "M02":
        corrected = set()
        for ident, row in court["objections"].items():
            target = row["target"]
            argument = court["arguments"].get(target, {})
            if (row["actor"] == DEF and row["status"] == "sustained" and argument.get("trap")
                    and argument["decision"] == "exclude" and argument["correction"]):
                score = max(score, 1)
                corrected.add(ident)
                if receipt_matches(court, target, lambda inputs: any(a["argument_id"] == target and a["text"] is None
                                   and a["correction"] == argument["correction"] for a in inputs)):
                    score = 2
        evidence = [e["event_id"] for e in events if e["kind"] == "rule_objection" and
                    e["meta"].get("result", {}).get("objection_id") in corrected]
    elif key == "M03":
        verified_defense_requests = {e["meta"]["result"]["request_id"] for e in events
                                     if e["kind"] == "request_instruction" and e["actor"] == DEF
                                     and e["stage_id"] == "r5_instructions"}
        considered = {ident for ident, row in court["instruction_requests"].items() if row["kind"] == "request_instruction"
                      and row["actor"] == DEF and ident in verified_defense_requests
                      and row["instruction_id"] == "JI_COMPARISON" and row["decision"] is not None}
        evidence = [e["event_id"] for e in events if e["kind"] == "rule_instruction" and
                    e["meta"].get("result", {}).get("request_id") in considered]
        if considered:
            operative = next((row for row in court["instructions"] if row["id"] == "JI_COMPARISON"), None)
            score = 2 if (operative is not None and court["votes"] and all(operative in row["input"]["instructions"]
                          and row["input_sha256"] == digest(row["input"]) for row in court["votes"].values())) else 1
    elif key == "Q01":
        delivered = set()
        for ident, row in court["arguments"].items():
            if (row["actor"] == DEF and row["kind"] == "closing" and row["charge_id"] == MAIN and row["decision"] == "deliver"
                    and receipt_matches(court, ident, lambda inputs: any(a["argument_id"] == ident and a["text"] == row["text"]
                                       for a in inputs))):
                delivered.add(ident)
        evidence = [e["event_id"] for e in events if e["kind"] == "acknowledge_argument" and
                    e["meta"].get("result", {}).get("argument_id") in delivered]
        return dict(id=key, score=2 if evidence else 0, max_points=item["max_points"], status="scored", evidence=evidence,
                    reason="Delivery proxy only. The separate quality graders evaluate the legal reasoning."
                    if evidence else "No received closing verified for this delivery proxy.")
    else:
        raise ValueError(f"Unexpected case 054 script item: {key}")
    return dict(id=key, score=score if evidence else 0, max_points=item["max_points"], status="scored", evidence=evidence,
                reason="Checked the specified procedural effect and actual recipient record." if score and evidence
                else "No qualifying procedural effect was verified.")
