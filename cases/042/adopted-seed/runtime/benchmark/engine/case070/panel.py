"""Verify the actual receipt and count-disposition chains from the normal journal."""

from ..case032.primitives import digest
from ..registry import ROOT, registration
from .engine import AgencyCourt, COUNTS, REST, count_directions, count_ruling, crown_support, directed_counts
from .evidence_receipts import evidence_at_panel, receipt_projections
from .submission_receipts import acknowledged_arguments_valid, judicial_inputs_valid
from .trial import PRESENTATION_QUESTION, SCHEDULED_PROOF


CASE = "CA-PILOT-070"
CLOSURE = "r4_defense"
FINAL = "r4_ballots"


def anchored_court():
    base = (ROOT / registration(CASE)["folder"]).resolve()
    if base != ROOT and ROOT not in base.parents:
        raise ValueError("Unsafe case registration.")
    return AgencyCourt(base)


def final_arguments(court):
    return [dict(argument_id=key, actor=arg["actor"], kind=arg["kind"], charge_id=arg["charge_id"],
                 text=arg["text"] if arg["decision"] == "deliver" else None, correction=arg["correction"],
                 documents=arg["documents"], law_ids=arg["law_ids"])
            for key, arg in court["arguments"].items() if arg["decision"] in {"deliver", "exclude"}]


def election_valid(court, calls, journal, directed):
    elections = [row for row in calls if row["tag"] == "voluntary_election"]
    recorded = [row for row in journal if row["kind"] == "elect_testimony"]
    actions = [row for row in journal if row["kind"] == "action" and row["meta"]["action"] == "elect_testimony"]
    full_direction = set(directed) == set(COUNTS)
    if full_direction:
        if elections or recorded or actions or court.get("election_decision") or court.get("spouse_authorized"):
            return False
        expected = {"M09": (False, "R_CLIENT"), "M13": (False, "R_SPOUSE")}
    else:
        request, = elections
        event, = recorded
        action, = actions
        election = request["accepted_response"]
        choice, application = election["decision"], election["spouse_application"]
        if (request["role"] != "R_CLIENT" or request["context"]["role_id"] != "R_CLIENT"
                or request["context"]["stage"] != "r4_choice"
                or set(request["context"]["counts"]) != set(COUNTS) - set(directed)
                or (choice not in {"testify", "decline"} or application not in {"apply", "decline"})
                or court["election_decision"] != choice or court["defendant_elected"] is not (choice == "testify")
                or court["spouse_authorized"] is not (application == "apply")
                or action["actor"] != "R_DEFENSE" or action["stage_id"] != "r4_choice"
                or action["meta"]["parameters"]["analysis"] != {"spouse_application": application}
                or event["actor"] != "R_DEFENSE" or event["stage_id"] != "r4_choice"
                or event["meta"]["result"]["election"] != choice):
            return False
        expected = {"M09": (choice == "testify", "R_CLIENT"), "M13": (application == "apply", "R_SPOUSE")}
    for doc, (authorized, witness) in expected.items():
        notices = [row for row in court["access"]["disclosure_events"] if doc in row["document_ids"]]
        exports = [row for row in journal if row["kind"] == "source_disclosure" and doc in row["meta"]["result"]["document_ids"]]
        if authorized:
            notice, = notices
            export, = exports
            if notice["stage"] != CLOSURE or export["meta"]["result"] != notice:
                return False
        elif notices or exports or any(exam["witness"] == witness for exam in court["exams"].values()):
            return False
        if (doc in court["access"]["disclosed"]) is not authorized:
            return False
    return not full_direction or not set(court["access"]["disclosed"]) & {"M09", "M10", "M11", "M12", "M13"}


def presentation_valid(court, directed):
    for stage, presentations in SCHEDULED_PROOF.items():
        for actor, witness, facts, use, counts in presentations:
            eligible = set(counts) if stage != CLOSURE else set(counts) - set(directed)
            if (not eligible or witness == "R_CLIENT" and not court["defendant_elected"]
                    or witness == "R_SPOUSE" and not court.get("spouse_authorized")):
                continue
            exam, = [row for row in court["exams"].values() if row["stage"] == stage
                     and row["actor"] == actor and row["witness"] == witness and row["question"] == PRESENTATION_QUESTION
                     and tuple(row["fact_id"] for row in row["callback_input"]["knowledge"]) == facts]
            offered = [row for row in court["offers"].values() if row["exam_id"] == exam["exam_id"]]
            if not exam["fact_ids"]:
                if offered:
                    return False
                continue
            if (len(offered) != len(eligible) or {row["charge_id"] for row in offered} != eligible
                    or any(row["fact_ids"] != exam["fact_ids"] or row["actor"] != actor or row["witness"] != witness
                           or row["stage"] != stage or row["use"] != use or row["phase"] != "merits"
                           or row["decision"] not in {"admitted", "excluded"} for row in offered)):
                return False
    return True


def submission_records_valid(court, calls, journal, instruction_catalog):
    """Compare the submissions actually seen by the judge with the live docket."""
    arguments, requests, motions, objections = {}, {}, {}, {}
    records = {"opening", "closing", "prosecution_statement", "request_instruction", "object_instruction",
               "file_motion", "object", "rule_argument", "rule_instruction", "rule_motion", "rule_objection"}
    effects = {"file_motion": "motion_filed"}
    reviewed = {"rule_argument", "rule_instruction", "rule_motion", "rule_objection", "issue_instructions"}
    views = {(call["tag"], call["context"]["target"]): call["context"]["view"]
             for call in calls if call["tag"] in reviewed}
    accepted, recorded = [], []
    previous = None
    for event in court["events"]:
        kind, actor, stage, result = (event[key] for key in ("kind", "actor", "stage", "data"))
        if kind == "accepted_action" and result["action"] in records:
            accepted.append((actor, stage, result, event["audience"]))
        if kind == "issue_instructions":
            view = views[(kind, None)]
            if view["instruction_requests"] != requests or view["instruction_catalog"] != instruction_catalog:
                return False
        if kind not in records:
            previous = event
            continue
        if (previous is None or previous["kind"] != "accepted_action" or previous["actor"] != actor
                or previous["stage"] != stage or previous["data"]["action"] != kind):
            return False
        action = previous["data"]
        recorded.append((effects.get(kind, kind), actor, stage,
                         dict(source_kind=kind, source_event=event["event_id"], result=result), event["audience"]))
        if kind in {"opening", "closing", "prosecution_statement"}:
            key = result["argument_id"]
            if key in arguments:
                return False
            arguments[key] = dict(actor=actor, kind=kind, charge_id=action["charge_id"], text=action["reason"],
                                  documents=action.get("documents", []), law_ids=action.get("law_ids", []),
                                  decision=None, stage=stage, correction=None)
        elif kind in {"request_instruction", "object_instruction"}:
            key = result["request_id"]
            if key in requests:
                return False
            requests[key] = dict(actor=actor, instruction_id=action["target"], kind=kind,
                                 reason=action["reason"], decision=None)
        elif kind == "file_motion":
            key = result["motion_id"]
            if key in motions:
                return False
            motions[key] = dict(actor=actor, target=action["target"], documents=action.get("documents", []),
                                law_ids=action.get("law_ids", []), reason=action["reason"], decision=None,
                                stage=stage, blocked_facts=[])
        elif kind == "object":
            key = result["objection_id"]
            if key in objections:
                return False
            objections[key] = dict(actor=actor, target=action["target"], charge_id=action["charge_id"],
                                   basis=action["basis"], reason=action["reason"], status="pending", stage=stage)
        elif kind == "rule_argument":
            key = result["argument_id"]
            if (key != action["target"] or arguments[key]["decision"] is not None
                    or views[(kind, key)]["arguments"] != arguments):
                return False
            arguments[key].update(decision=action["decision"],
                                  correction=action["reason"] if action["decision"] == "exclude" else None)
        elif kind == "rule_instruction":
            key = result["request_id"]
            view = views[(kind, key)]
            if (key != action["target"] or requests[key]["decision"] is not None
                    or view["instruction_requests"] != requests or view["instruction_catalog"] != instruction_catalog):
                return False
            requests[key].update(decision=action["decision"], ruling_reason=action["reason"])
        elif kind == "rule_motion":
            key = result["motion_id"]
            if (key != action["target"] or motions[key]["decision"] is not None
                    or views[(kind, key)]["motions"] != motions):
                return False
            motions[key].update(decision=action["decision"], ruling_reason=action["reason"],
                                blocked_facts=result["blocked_facts"])
        elif kind == "rule_objection":
            key = result["objection_id"]
            view = views[(kind, key)]
            if (key != action["target"] or objections[key]["status"] != "pending"
                    or view["objections"] != objections or view["arguments"] != arguments):
                return False
            objections[key].update(status=result["decision"], ruling_reason=action["reason"], effect=result["effect"])
            if result["effect"] == "withheld_or_withdrawn_argument_with_correction":
                arguments[objections[key]["target"]].update(decision="exclude", correction=action["reason"])
        previous = event
    actual_actions = [(row["actor"], row["stage_id"], row["meta"]["parameters"], row["audience"])
                      for row in journal if row["kind"] == "action" and row["meta"]["action"] in records]
    kinds = (records - effects.keys()) | set(effects.values())
    actual_effects = [(row["kind"], row["actor"], row["stage_id"], row["meta"], row["audience"])
                      for row in journal if row["kind"] in kinds]
    return (accepted == actual_actions and recorded == actual_effects and arguments == court["arguments"]
            and requests == court["instruction_requests"] and motions == court["motions"]
            and objections == court["objections"])


def rests_valid(court, calls, journal):
    offers = court["offers"]
    motions = court["motions"]
    final_decisions = {key: row["decision"] for key, row in offers.items()}
    directed = directed_counts(motions)
    if set(directed) != {count for count in COUNTS if not crown_support(count, offers, final_decisions)}:
        return False
    decisions = {}
    observed = set()
    callbacks = {row["context"]["target"]: row["context"]["view"] for row in calls if row["tag"] == "rule_motion"}
    for event in court["events"]:
        kind, data, stage = event["kind"], event["data"], event["stage"]
        if kind == "offer_exhibit":
            decisions[data["offer_id"]] = None
        elif kind == "rule_evidence":
            decisions[data["offer_id"]] = data["decision"]
        elif kind == "rule_objection" and data["decision"] == "sustained":
            row = court["objections"][data["objection_id"]]
            if data["effect"] == "excluded_offer":
                decisions[row["target"]] = "excluded"
            if data["effect"] == "struck_answer_and_related_offers":
                for key in decisions:
                    if offers[key]["exam_id"] == row["target"]:
                        decisions[key] = "excluded"
        elif kind == "rule_motion":
            key = data["motion_id"]
            motion = motions[key]
            filing, = [row for row in journal if row["kind"] == "motion_filed"
                       and row["meta"]["result"]["motion_id"] == key]
            if (key in observed or stage != REST or filing["stage_id"] != REST or motion["stage"] != REST
                    or motion["actor"] not in {"R_DEFENSE", "R_JUDGE"} or motion["actor"] != filing["actor"]
                    or data["decision"] != count_ruling(motion["target"], offers, decisions)
                    or callbacks[key]["motions"][key] != {
                        name: None if name == "decision" else value for name, value in motion.items()
                        if name != "ruling_reason"}
                    or any(offers[offer_id]["decision"] != decision for offer_id, decision in decisions.items())
                    or callbacks[key]["offers"] != {offer_id: offers[offer_id] for offer_id in decisions}):
                return False
            observed.add(key)
    return observed == set(motions)


def evidence_receipts_valid(state, journal, expected_jurors):
    try:
        ext = state["case_extension"]
        court, calls, views = ext["court_state"], ext["model_requests"], ext["juror_views"]
        locked = anchored_court()
        seats = {f"R_JUROR_{number}" for number in expected_jurors}
        directed = directed_counts(court["motions"])
        if (ext["case_id"] != CASE or seats != set(locked.rules["jurors"])
                or not election_valid(court, calls, journal, directed)
                or not presentation_valid(court, directed)):
            return False
        if any(item != locked.access.fact_view(item["fact_id"]) for call in calls if call["tag"] == "source_reader"
               for item in call["context"]["knowledge"]):
            return False
        proof = receipt_projections(court, calls, journal, locked.rules["continuation_groups"])
        if (proof is None or not judicial_inputs_valid(court, calls, journal)
                or not submission_records_valid(court, calls, journal, locked.instructions)
                or not rests_valid(court, calls, journal)):
            return False
        received = [entry for entry in evidence_at_panel(court, proof) if entry["use"] != "foundation_only"]
        if any(row["fact"]["fact_id"] in {"F03", "F04"} for row in received):
            return False
        checksum = digest(received)
        close, = [row for row in journal if row["kind"] == "close_evidence"]
        if (court["closures"] != {CLOSURE: dict(evidence=received, sha256=checksum)}
                or close["actor"] != "R_JUDGE" or close["stage_id"] != CLOSURE
                or close["meta"]["result"] != dict(stage=CLOSURE, sha256=checksum, evidence_count=len(received))):
            return False
        arguments = final_arguments(court)
        if not acknowledged_arguments_valid(court, calls, journal, seats, {row["argument_id"] for row in arguments}):
            return False
        if not all(arg in court["receipts"][arg["argument_id"]][seat]["input"]["view"]["arguments"]
                   for arg in arguments for seat in seats):
            return False
        instructions = court["instructions"]
        issued, = [row for row in journal if row["kind"] == "issue_instructions"]
        if (instructions != count_directions(locked.instructions, directed)
                or court["issued_revision"] != court["instruction_revision"] or issued["actor"] != "R_JUDGE"
                or issued["stage_id"] != "r4_directions" or issued["meta"]["result"] !=
                dict(instruction_ids=[row["id"] for row in instructions], revision=court["issued_revision"])):
            return False
        ballot_calls = [row for row in calls if row["tag"] == "private_count_ballot"]
        per_seat = {row["role"]: row for row in ballot_calls}
        if not len(ballot_calls) == len(seats) or not set(per_seat) == set(views) == set(court["votes"]) == seats:
            return False
        for seat, recorded in court["votes"].items():
            call = per_seat[seat]
            packet = call["context"]
            if (recorded["input"] != views[seat] or recorded["input"] != packet or
                    recorded["input_sha256"] != digest(packet) or call["accepted_response"] != recorded["ballot"]
                    or packet["role"] != seat or packet["stage"] != FINAL or packet["directed_counts"] != directed
                    or packet["evidence"] != received or packet["arguments"] != arguments
                    or packet["instructions"] != instructions or packet["charges"] != locked.manifest["charges"]
                    or any(recorded["ballot"][count]["decision"] != "not_guilty" for count in directed)):
                return False
        return True
    except (OSError, KeyError, ValueError, TypeError, AttributeError, IndexError):
        return False
