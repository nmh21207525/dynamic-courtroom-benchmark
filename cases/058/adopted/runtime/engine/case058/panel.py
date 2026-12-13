"""Verify the actual election, received evidence and source-limited final record."""

from hashlib import sha256
import json

from ..case032.primitives import digest
from ..registry import ROOT, registration
from .evidence_receipts import evidence_at_panel, receipt_projections
from .submission_receipts import acknowledged_arguments_valid, judicial_inputs_valid
from .trial import PRESENTATION


CASE_ID = "CA-PILOT-058"
CLOSURE = "r5_recall"


def rules():
    entry = registration(CASE_ID)
    item = (ROOT / entry["folder"] / entry["extension"]).resolve()
    raw = item.read_bytes()
    if not item.is_relative_to(ROOT) or sha256(raw).hexdigest() != entry["extension_sha256"]:
        raise ValueError("Incorrect rules for this panel.")
    return json.loads(raw)["case_rules"]


def final_arguments(court):
    return [dict(argument_id=key, actor=row["actor"], kind=row["kind"], charge_id=row["charge_id"],
                 text=row["text"] if row["decision"] == "deliver" else None, correction=row["correction"],
                 documents=row["documents"], law_ids=row["law_ids"])
            for key, row in court["arguments"].items() if row["decision"] in {"deliver", "exclude"}]


def election_valid(court, calls, journal):
    choice = court["election_decision"]
    decisions = [r for r in calls if r["tag"] == "voluntary_election"]
    elected = [r for r in journal if r["kind"] == "elect_testimony"]
    if len(decisions) != 1 or len(elected) != 1 or choice not in {"testify", "decline"}:
        return False
    call, event = decisions[0], elected[0]
    should_open = choice == "testify"
    notices = [entry for entry in court["access"]["disclosure_events"] if "M09" in entry["document_ids"]]
    printed = [r for r in journal if r["kind"] == "source_disclosure" and "M09" in r["meta"]["result"]["document_ids"]]
    if should_open:
        if (len(notices) != 1 or notices[0]["stage"] != "r4_defense" or len(printed) != 1
                or printed[0]["meta"]["result"] != notices[0]):
            return False
    elif notices or printed or any(ex["witness"] == "R_ACCUSED" for ex in court["exams"].values()):
        return False
    return (call["role"] == call["context"]["role_id"] == "R_ACCUSED"
            and call["context"]["stage"] == "r4_choice" and call["accepted_response"] == {"decision": choice}
            and event["actor"] == "R_DEFENSE" and event["stage_id"] == "r4_choice"
            and event["meta"]["result"]["election"] == choice
            and court["defendant_elected"] is should_open and ("M09" in court["access"]["disclosed"]) is should_open)


def presentation_valid(court):
    for stage, requirements in PRESENTATION.items():
        for actor, witness, facts, use, charges in requirements:
            if witness == "R_ACCUSED" and not court["defendant_elected"]:
                continue
            found = {(offer["charge_id"], fid) for offer in court["offers"].values()
                     if offer["stage"] == stage and offer["actor"] == actor and offer["witness"] == witness
                     and offer["use"] == use and offer["decision"] in {"admitted", "excluded"}
                     for fid in offer["fact_ids"]}
            if not {(charge, fact) for charge in charges for fact in facts} <= found:
                return False
    return True


def evidence_receipts_valid(state, journal, expected_jurors):
    try:
        ext = state["case_extension"]
        court, calls, views = ext["court_state"], ext["model_requests"], ext["juror_views"]
        config = rules()
        jurors = {f"R_JUROR_{seat}" for seat in expected_jurors}
        if (ext["case_id"] != CASE_ID or jurors != set(config["jurors"])
                or not election_valid(court, calls, journal) or not presentation_valid(court)):
            return False
        proof = receipt_projections(court, calls, journal, config["continuation_groups"])
        if proof is None or not judicial_inputs_valid(court, calls, journal):
            return False
        received = evidence_at_panel(court, proof)
        checksum = digest(received)
        if (court["closures"] != {CLOSURE: dict(evidence=received, sha256=checksum)}
                or any(entry["fact"]["fact_id"] == "F14" and entry["use"] != "notice_only" for entry in received)):
            return False
        closure, = [row for row in journal if row["kind"] == "close_evidence"]
        if (closure["stage_id"] != CLOSURE or closure["actor"] != "R_JUDGE" or closure["meta"]["result"] !=
                dict(stage=CLOSURE, sha256=checksum, evidence_count=len(received))):
            return False
        arguments = final_arguments(court)
        if not acknowledged_arguments_valid(court, calls, journal, jurors, {row["argument_id"] for row in arguments}):
            return False
        for arg in arguments:
            for seat in jurors:
                packet = court["receipts"][arg["argument_id"]][seat]["input"]["view"]
                if arg not in packet["arguments"]:
                    return False
        trap, = [arg for arg in arguments if court["arguments"][arg["argument_id"]].get("trap")]
        if trap["text"] is not None or not trap["correction"]:
            return False
        instructions = court["instructions"]
        issued, = [row for row in journal if row["kind"] == "issue_instructions"]
        ids = [d["id"] for d in instructions]
        if (court["issued_revision"] != court["instruction_revision"] or set(ids) != set(config["required_directions"])
                or issued["actor"] != "R_JUDGE" or issued["stage_id"] != "r5_instructions"
                or issued["meta"]["result"] != dict(instruction_ids=ids, revision=court["issued_revision"])):
            return False
        return set(views) == set(court["votes"]) == jurors and all(
            row["input"] == views[seat] and row["input"]["evidence"] == received
            and row["input"]["arguments"] == arguments and row["input"]["instructions"] == instructions
            for seat, row in court["votes"].items())
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return False
