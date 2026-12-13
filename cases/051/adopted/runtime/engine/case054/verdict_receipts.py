"""Verify independent merits and conditional prior ballots, evidence and disposition."""

from ..case032.primitives import digest
from .court import INQUIRY, MAIN, MERITS, OTHER, PRIOR, PRIOR_DIRECTION, PRIOR_DOC, REQUIRED_DIRECTIONS, END
from .evidence_receipts import evidence_at_panel, receipt_projections
from .submission_receipts import acknowledged_arguments_valid, judicial_inputs_valid


MERITS_COUNTS = (MAIN, OTHER)
FINAL_EFFECTS = {"vote_counts": "jury_vote", "vote_prior": "vote_prior", "finalize_merits": "finalize_merits",
                 "open_prior_ballots": "open_prior_ballots", "finalize_prior": "finalize_prior",
                 "finalize_verdict": "verdict", "receive_report": "receive_report",
                 **{name: name for name in ("request_instruction", "object_instruction", "rule_instruction",
                                            "issue_instructions", "acknowledge_argument", "source_disclosure")}}


def outcome(ballots, counts):
    results = {}
    for count in counts:
        decisions = {ballot[count]["decision"] for ballot in ballots}
        results[count] = next(iter(decisions)) if len(decisions) == 1 else "hung"
    return results


def panel_valid(votes, callbacks, actions, roles, stage, tag, counts, choices):
    if set(votes) != set(callbacks) or set(votes) != set(actions) or set(votes) != roles:
        return False
    for role, receipt in votes.items():
        ballot, packet = receipt["ballot"], receipt["input"]
        call, action = callbacks[role], actions[role]
        if (packet["role"] != role or packet["stage"] != stage or call["role"] != role or call["tag"] != tag
                or call["context"] != packet or call["accepted_response"] != ballot or set(ballot) != set(counts)
                or action["votes"] != ballot or receipt["input_sha256"] != digest(packet)
                or action["analysis"]["input_sha256"] != receipt["input_sha256"]):
            return False
        for item in ballot.values():
            if (set(item) != {"decision", "reason"} or item["decision"] not in choices
                    or not isinstance(item["reason"], str) or not item["reason"].strip()):
                return False
    return True


def journal_actions(court, journal):
    actions, results = [], []
    votes = {"vote_counts": {}, "vote_prior": {}}
    by_kind = {key: [] for key in FINAL_EFFECTS}
    for entry in court["events"]:
        kind, actor, stage, data, audience = (entry[key] for key in ("kind", "actor", "stage", "data", "audience"))
        if kind == "accepted_action" and data["action"] in FINAL_EFFECTS:
            actions.append((actor, stage, audience, data))
            if data["action"] in votes:
                panel = votes[data["action"]]
                expected_stage = MERITS if data["action"] == "vote_counts" else INQUIRY
                if actor in panel or audience != [actor] or stage != expected_stage:
                    raise ValueError("Invalid private ballot action")
                panel[actor] = data
        if kind in FINAL_EFFECTS:
            results.append((FINAL_EFFECTS[kind], actor, stage, audience,
                            {"source_kind": kind, "source_event": entry["event_id"], "result": data}))
            by_kind[kind].append((actor, stage, audience, data))
    recorded_actions = [(e["actor"], e["stage_id"], e["audience"], e["meta"]["parameters"])
                        for e in journal if e["kind"] == "action" and e["meta"]["action"] in FINAL_EFFECTS]
    recorded_results = [(e["kind"], e["actor"], e["stage_id"], e["audience"], e["meta"])
                        for e in journal if e["kind"] in FINAL_EFFECTS.values()]
    if actions != recorded_actions or results != recorded_results:
        raise ValueError("Missing or inconsistent verdict journal projection")
    return votes, by_kind


def result_matches(effects, kind, stage, wanted):
    records = effects[kind]
    return len(records) == 1 and (records[0][0], records[0][1], records[0][3]) == ("R_JUDGE", stage, wanted)


def private_effects_match(effects, kind, roles, stage, data):
    observed = effects[kind]
    return len(observed) == len(roles) and all((role, stage, [role], data) in observed for role in roles)


def separate_prior(court, roles, facts, actions, effects, prior_triggered):
    votes = court["prior_votes"]
    callback = court["prior_requests"]
    deferred = [offer for offer in court["offers"].values() if offer["stage"] == INQUIRY]
    if not prior_triggered:
        return (not votes and not callback and not actions and not deferred and not court["prior_arguments"]
                and not any(exam["stage"] == INQUIRY for exam in court["exams"].values())
                and court["opened_prior"] is False and court["prior_outcome"] is None
                and PRIOR_DOC not in court["access"]["disclosed"]
                and not any(effects[key] for key in ("open_prior_ballots", "vote_prior", "finalize_prior")))
    from ..case_service_v1.court import unanswered_sources
    if (not court["opened_prior"] or PRIOR_DOC not in court["access"]["disclosed"] or
            (not deferred and "F48" not in unanswered_sources(court,actor="R_PROSECUTOR",charge=MAIN,stage=INQUIRY))
            or any(row["charge_id"] != MAIN or row["use"] != "prior_identity" or row["phase"] != "hearing" for row in deferred)
            or not panel_valid(votes, callback, actions, roles, INQUIRY, "private_prior_ballot", (PRIOR,), {"proved", "not_proved"})):
        return False
    selected = [dict(offer_id=key, fact=facts[(row["exam_id"], fact)], use=row["use"])
                for key, row in court["offers"].items() if row["stage"] == INQUIRY and row["decision"] == "admitted"
                for fact in row["fact_ids"]]
    arguments = list(court["prior_arguments"].values())
    for role, vote in votes.items():
        if vote["input"] != dict(role=role, stage=INQUIRY, allegation_id=PRIOR, parent_charge=MAIN,
                                 evidence=selected, arguments=arguments, instruction=PRIOR_DIRECTION):
            return False
    prior_result = outcome([vote["ballot"] for vote in votes.values()], (PRIOR,))[PRIOR]
    return (prior_result == court["prior_outcome"]
            and result_matches(effects, "open_prior_ballots", INQUIRY, dict(allegation_id=PRIOR, state="awaiting_private_ballots"))
            and private_effects_match(effects, "vote_prior", roles, INQUIRY,
                                      dict(allegation_id=PRIOR, ballot_recorded=True, private=True))
            and result_matches(effects, "finalize_prior", INQUIRY,
                               dict(allegation_id=PRIOR, decision=prior_result, parent_charge=MAIN)))


def ordered_findings(court, reaches_prior):
    phases = {"finalize_merits": 1, "open_prior_ballots": 2, "vote_prior": 3, "finalize_prior": 4, "finalize_verdict": 5}
    ordered = [phases.get(row["kind"], 0) for row in court["events"] if row["kind"] in phases]
    expected = [1, 2, *([3] * len(court["prior_votes"])), 4, 5] if reaches_prior else [1, 5]
    return (ordered == expected
            and all(row["stage"] == INQUIRY for row in court["exams"].values() if PRIOR_DOC in row["documents"])
            and all(row["stage"] == INQUIRY for row in court["offers"].values() if PRIOR_DOC in row["documents"]))


def prior_export(state):
    court = state["case_extension"]["court_state"]
    reached = court["opened_prior"]
    return dict(allegation_id=PRIOR, parent_charge=MAIN, status="completed" if reached else "skipped",
                finding=court["prior_outcome"], juror_inputs=[
                    dict(juror=int(role.rsplit("_", 1)[1]), context=vote["input"], input_sha256=vote["input_sha256"],
                         count_vote=vote["ballot"], provider_requests=[court["prior_requests"][role]])
                    for role, vote in sorted(court["prior_votes"].items())])


def verify_final_record(state, journal, juror_seats, exported=None):
    """Bind both verdict stages to accepted private ballots and the evidence actually received."""
    try:
        extension = state["case_extension"]
        flags = state["flags"]
        if (extension["case_id"] != "CA-PILOT-054" or flags.get("termination_reason")
                or flags["verdict_done"] is not True or set(juror_seats) != set(range(1, 13))):
            return False
        roles = {f"R_JUROR_{seat}" for seat in juror_seats}
        court, calls = extension["court_state"], extension["model_requests"]
        facts = receipt_projections(court, calls, journal)
        if facts is None or not judicial_inputs_valid(court, calls, journal) or not acknowledged_arguments_valid(court, calls, journal, roles):
            return False
        actions, effects = journal_actions(court, journal)
        merit_calls = [row for row in calls if row["tag"] == "private_count_ballot"]
        votes = court["votes"]
        if len(merit_calls) != len(roles) or not panel_valid(votes, {row["role"]: row for row in merit_calls},
                actions["vote_counts"], roles, MERITS, "private_count_ballot", MERITS_COUNTS, {"guilty", "not_guilty"}):
            return False
        projected = evidence_at_panel(court, facts)
        closure_hash = digest(projected)
        if court["closures"] != {"r4_comparison": {"evidence": projected, "sha256": closure_hash}}:
            return False
        closures = [event for event in journal if event["kind"] == "close_evidence"]
        if (len(closures) != 1 or closures[0]["actor"] != "R_JUDGE" or closures[0]["stage_id"] != "r4_comparison"
                or closures[0]["meta"]["result"] != dict(stage="r4_comparison", sha256=closure_hash, evidence_count=len(projected))):
            return False
        report = court["reported_defense"]
        if not report or not result_matches(effects, "receive_report", "r4_comparison", report):
            return False
        actual_views = extension["juror_views"]
        if set(actual_views) != roles:
            return False
        for role, vote in votes.items():
            packet = vote["input"]
            if (packet != actual_views[role] or packet["evidence"] != projected or "deferred_issue" in packet
                    or packet["reported_defense"] != report or packet["instructions"] != court["instructions"]
                    or not REQUIRED_DIRECTIONS <= {row["id"] for row in packet["instructions"]}):
                return False
        ballots = [row["ballot"] for row in votes.values()]
        aggregate = outcome(ballots, MERITS_COUNTS)
        reached = aggregate[MAIN] == "guilty"
        summaries = [dict(juror=int(role.rsplit("_", 1)[1]), reason="; ".join(entry["reason"] for entry in row["ballot"].values()),
                          **{key: entry["decision"] for key, entry in row["ballot"].items()}) for role, row in sorted(votes.items())]
        if (flags["jury_votes"] != summaries or aggregate != flags["verdict"] or aggregate != court["verdict"]
                or aggregate != court["merits_verdict"] or not result_matches(effects, "finalize_merits", MERITS, aggregate)
                or not result_matches(effects, "finalize_verdict", END, aggregate)
                or not private_effects_match(effects, "vote_counts", roles, MERITS, dict(ballot_recorded=True, private=True))
                or not ordered_findings(court, reached)
                or not separate_prior(court, roles, facts, actions["vote_prior"], effects, reached)):
            return False
        if exported is not None:
            return (exported["admitted_evidence"] == projected
                    and ("prior_inquiry" not in exported or exported["prior_inquiry"] == prior_export(state))
                    and all(exported[field] == vote["input"][field] for field in ("arguments", "instructions")
                            for vote in votes.values()))
        return True
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
