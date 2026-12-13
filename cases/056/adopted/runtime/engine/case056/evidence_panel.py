"""Verify the recorded chain from source readers to the closed four-count panel."""

from hashlib import sha256
import json

from ..case032.primitives import digest
from ..registry import ROOT, registration
from .evidence_receipts import evidence_at_panel, receipt_projections
from .submission_receipts import acknowledged_arguments_valid, judicial_inputs_valid


CASE_ID = "CA-PILOT-056"
CLOSURE = "r5_other_lot"


def configured_rules():
    record = registration(CASE_ID)
    extension = (ROOT / record["folder"] / record["extension"]).resolve(strict=True)
    if not extension.is_relative_to(ROOT):
        raise ValueError("The registered evidence extension must stay inside the runtime")
    raw = extension.read_bytes()
    if sha256(raw).hexdigest() != record["extension_sha256"]:
        raise ValueError("The registered evidence extension does not match")
    return json.loads(raw)["case_rules"]


def directions_valid(court, journal):
    kinds = {"request_instruction", "object_instruction", "rule_instruction", "issue_instructions"}
    actual = [(row["kind"], row["actor"], row["stage"], row["data"], row["event_id"]) for row in court["events"] if row["kind"] in kinds]
    projected = [(row["kind"], row["actor"], row["stage_id"], row["meta"]["result"], row["meta"]["source_event"])
                 for row in journal if row["kind"] in kinds]
    issued = [row for row in actual if row[0] == "issue_instructions"]
    return (actual == projected and bool(issued) and issued[-1][1:4] == ("R_JUDGE", "r5_directions", {
        "instruction_ids": [row["id"] for row in court["instructions"]], "revision": court["instruction_revision"]})
        and court["issued_revision"] == court["instruction_revision"])


def evidence_receipts_valid(state, journal, juror_numbers):
    try:
        extension = state["case_extension"]
        if extension["case_id"] != CASE_ID:
            return False
        court, calls = extension["court_state"], extension["model_requests"]
        rules = configured_rules()
        jurors = {f"R_JUROR_{seat}" for seat in juror_numbers}
        if jurors != set(rules["jurors"]) or rules["closure_stages"] != [CLOSURE]:
            return False
        returned_facts = receipt_projections(court, calls, journal, rules["continuation_groups"])
        if returned_facts is None or not judicial_inputs_valid(court, calls, journal) or not directions_valid(court, journal):
            return False
        arguments = [dict(argument_id=key, actor=row["actor"], kind=row["kind"], charge_id=row["charge_id"],
                          text=row["text"] if row["decision"] == "deliver" else None, correction=row["correction"],
                          documents=[] if row["stage"] == CLOSURE else row["documents"],
                          law_ids=[] if row["stage"] == CLOSURE else row["law_ids"])
                     for key, row in court["arguments"].items()
                     if row["decision"] == "exclude" or (row["decision"] == "deliver" and row["stage"] != CLOSURE)]
        if not acknowledged_arguments_valid(court, calls, journal, jurors, {row["argument_id"] for row in arguments}):
            return False
        evidence = evidence_at_panel(court, returned_facts)
        checksum = digest(evidence)
        if court["closures"] != {CLOSURE: dict(evidence=evidence, sha256=checksum)}:
            return False
        closed = [row for row in journal if row["kind"] == "close_evidence"]
        if (len(closed) != 1 or closed[0]["actor"] != "R_JUDGE" or closed[0]["stage_id"] != CLOSURE
                or closed[0]["meta"]["result"] != dict(stage=CLOSURE, sha256=checksum, evidence_count=len(evidence))):
            return False
        votes, views = court["votes"], extension["juror_views"]
        if set(votes) != jurors or set(views) != jurors:
            return False
        return all(entry["input"] == views[role] and entry["input"]["evidence"] == evidence
                   and entry["input"]["arguments"] == arguments and entry["input"]["instructions"] == court["instructions"]
                   for role, entry in votes.items())
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False
