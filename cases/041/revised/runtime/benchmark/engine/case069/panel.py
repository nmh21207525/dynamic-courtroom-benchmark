"""Verify the 069 panel against the actual source and court receipts."""

from ..case032.primitives import digest
from ..registry import ROOT, registration
from .engine import DOCUMENTARY, FourRoundCourt, rest_proof_routes
from .evidence_receipts import evidence_at_panel, receipt_projections
from .submission_receipts import acknowledged_arguments_valid, judicial_inputs_valid
from .trial import PRESENTATIONS, PRESENTATION_QUESTION


CASE = "CA-PILOT-069"
CLOSURE = "r4_final_rest"


def anchored_court():
    candidate = (ROOT / registration(CASE)["folder"]).resolve()
    if candidate != ROOT and ROOT not in candidate.parents:
        raise ValueError("Unsafe case registration.")
    return FourRoundCourt(candidate)


def final_arguments(court):
    return [dict(argument_id=key, actor=row["actor"], kind=row["kind"], charge_id=row["charge_id"],
                 text=row["text"] if row["decision"] == "deliver" else None, correction=row["correction"],
                 documents=row["documents"], law_ids=row["law_ids"])
            for key, row in court["arguments"].items() if row["decision"] in {"deliver", "exclude"}]


def election_valid(court, requests, journal):
    call, = [record for record in requests if record["tag"] == "voluntary_election"]
    event, = [record for record in journal if record["kind"] == "elect_testimony"]
    decision = court["election_decision"]
    elected = decision == "testify"
    published = [event for event in journal if event["kind"] == "source_disclosure"
                 and "M11" in event["meta"]["result"]["document_ids"]]
    notices = [entry for entry in court["access"]["disclosure_events"] if "M11" in entry["document_ids"]]
    if elected:
        notice, = notices
        disclosure, = published
        if notice["stage"] != "r3_defense" or disclosure["meta"]["result"] != notice:
            return False
    elif notices or published or any(row["witness"] == "R_SELLER" for row in court["exams"].values()):
        return False
    return (decision in {"testify", "decline"} and court["defendant_elected"] is elected
            and ("M11" in court["access"]["disclosed"]) is elected
            and call["role"] == call["context"]["role_id"] == "R_SELLER" and call["context"]["stage"] == "r3_choice"
            and call["accepted_response"] == {"decision": decision}
            and event["actor"] == "R_DEFENSE" and event["stage_id"] == "r3_choice"
            and event["meta"]["result"]["election"] == decision)


def presentation_valid(court):
    for stage, work in PRESENTATIONS.items():
        for actor, witness, facts in work:
            if witness == "R_SELLER" and not court["defendant_elected"]:
                continue
            exam, = [row for row in court["exams"].values() if row["stage"] == stage and row["actor"] == actor
                     and row["witness"] == witness and row["question"] == PRESENTATION_QUESTION
                     and tuple(item["fact_id"] for item in row["callback_input"]["knowledge"]) == facts]
            offered = [row for row in court["offers"].values() if row["exam_id"] == exam["exam_id"]]
            if not exam["fact_ids"]:
                if offered:
                    return False
                continue
            offer, = offered
            if (offer["fact_ids"] != exam["fact_ids"] or offer["actor"] != actor or offer["witness"] != witness
                    or offer["stage"] != stage or offer["charge_id"] != "C01" or offer["use"] != "reported_account"
                    or offer["phase"] != "merits" or offer["decision"] not in {"admitted", "excluded"}):
                return False
    documentary = {row.get("documentary_id"): row["decision"] for row in court["offers"].values() if "documentary_id" in row}
    return documentary == {"S2": "admitted", "LETTER_AND_AFFIDAVIT": "excluded"}


def verify_rest(motion, result, offers, decisions):
    if motion is not None and motion["target"] not in {"MO_FIRST_REST", "MO_FINAL_REST"}:
        return True
    return bool(rest_proof_routes(offers, decisions)) and (
        motion is None or (motion["actor"] == "R_DEFENSE" and result["decision"] == "deny"))


def evidence_receipts_valid(state, journal, expected_jurors):
    try:
        extension = state["case_extension"]
        court, calls, views = extension["court_state"], extension["model_requests"], extension["juror_views"]
        locked = anchored_court()
        seats = {f"R_JUROR_{number}" for number in expected_jurors}
        if (seats != set(locked.rules["jurors"]) or extension["case_id"] != CASE
                or not election_valid(court, calls, journal) or not presentation_valid(court)):
            return False
        if any(fact != locked.access.fact_view(fact["fact_id"]) for request in calls if request["tag"] == "source_reader"
               for fact in request["context"]["knowledge"]):
            return False
        proof = receipt_projections(court, calls, journal, locked.rules["joined_passages"], DOCUMENTARY,
                                    {key: locked.access.fact_view(key) for key in ("F03", "F04")}, verify_rest)
        if proof is None or not judicial_inputs_valid(court, calls, journal):
            return False
        received = evidence_at_panel(court, proof)
        checksum = digest(received)
        actual = {entry["fact"]["fact_id"] for entry in received}
        if (not rest_proof_routes(court["offers"], {key: row["decision"] for key, row in court["offers"].items()})
                or actual & {"F35", "F36"}
                or not {"F03", "F04"} <= actual or court["closures"] != {CLOSURE: dict(evidence=received, sha256=checksum)}):
            return False
        close, = [row for row in journal if row["kind"] == "close_evidence"]
        if (close["actor"] != "R_JUDGE" or close["stage_id"] != CLOSURE
                or close["meta"]["result"] != dict(stage=CLOSURE, sha256=checksum, evidence_count=len(received))):
            return False
        arguments = final_arguments(court)
        if not acknowledged_arguments_valid(court, calls, journal, seats, {row["argument_id"] for row in arguments}):
            return False
        if not all(argument in court["receipts"][argument["argument_id"]][seat]["input"]["view"]["arguments"]
                   for argument in arguments for seat in seats):
            return False
        instructions = court["instructions"]
        issued, = [row for row in journal if row["kind"] == "issue_instructions"]
        if (instructions != locked.instructions or court["issued_revision"] != court["instruction_revision"]
                or issued["actor"] != "R_JUDGE" or issued["stage_id"] != "r4_directions"
                or issued["meta"]["result"] != dict(instruction_ids=[row["id"] for row in instructions],
                                                   revision=court["issued_revision"])):
            return False
        return seats == set(views) == set(court["votes"]) and all(
            record["input"] == views[seat] and record["input"]["evidence"] == received
            and record["input"]["arguments"] == arguments and record["input"]["instructions"] == instructions
            for seat, record in court["votes"].items())
    except (OSError, TypeError, KeyError, ValueError, AttributeError, IndexError):
        return False
