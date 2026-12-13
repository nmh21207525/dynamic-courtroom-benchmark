"""Original ballot-to-journal consistency check shared by the registered 069 and 070 adapters."""
from ..output_exports import _input_digest

FINAL_JURY_COUNTS = {"CA-PILOT-069": ("C01",), "CA-PILOT-070": ("C01", "C02")}


def reconciled_jury_outcome(case_id, state, expected_jurors, journal_events):
    """Verify each accepted final ballot, then derive the published result for every count."""
    counts = FINAL_JURY_COUNTS[case_id]
    ballot_stage = "r4_ballots" if case_id in {"CA-PILOT-069", "CA-PILOT-070"} else "r5_ballots"
    extension = state.get("case_extension")
    flags = state.get("flags")
    if not isinstance(extension, dict) or extension.get("case_id") != case_id or not isinstance(flags, dict):
        return False
    if set(expected_jurors) != set(range(1, 13)) or flags.get("termination_reason"):
        return False
    roles = {f"R_JUROR_{seat}" for seat in expected_jurors}
    court = extension.get("court_state")
    if not isinstance(court, dict) or court.get("court_orders") or court.get("termination"):
        return False
    votes = court.get("votes")
    views = extension.get("juror_views")
    if not isinstance(votes, dict) or set(votes) != roles or not isinstance(views, dict) or set(views) != roles:
        return False
    requests = extension.get("model_requests")
    records = court.get("events")
    if not isinstance(requests, list) or not isinstance(records, list):
        return False
    accepted = {}
    for call in requests:
        if not isinstance(call, dict):
            return False
        if call.get("tag") == "private_count_ballot":
            role = call.get("role")
            if not isinstance(role, str) or role not in roles or role in accepted:
                return False
            accepted[role] = call
    actions = {}
    verdict_events = []
    for event in records:
        if not isinstance(event, dict) or not isinstance(event.get("data"), dict):
            return False
        data = event["data"]
        if event.get("kind") == "accepted_action" and data.get("action") == "vote_counts":
            role = event.get("actor")
            if (not isinstance(role, str) or role not in roles or role in actions
                    or event.get("stage") != ballot_stage or event.get("audience") != [role]):
                return False
            actions[role] = data
        if event.get("kind") == "finalize_verdict":
            if event.get("actor") != "R_JUDGE" or event.get("stage") != ballot_stage:
                return False
            verdict_events.append((event.get("event_id"), data))
    if set(accepted) != roles or set(actions) != roles:
        return False
    if not isinstance(journal_events, list):
        return False
    journal_actions = {}
    published = []
    for event in journal_events:
        if not isinstance(event, dict) or not isinstance(event.get("meta"), dict):
            return False
        meta = event["meta"]
        if event.get("kind") == "action" and meta.get("action") == "vote_counts":
            role = event.get("actor")
            if (not isinstance(role, str) or role not in roles or role in journal_actions
                    or event.get("stage_id") != ballot_stage or event.get("audience") != [role]):
                return False
            journal_actions[role] = meta.get("parameters")
        if event.get("kind") == "verdict":
            if event.get("actor") != "R_JUDGE" or event.get("stage_id") != ballot_stage:
                return False
            published.append((meta.get("source_event"), meta.get("result")))
    if journal_actions != actions or len(verdict_events) != 1 or published != verdict_events:
        return False
    from ..registry import handler, registration
    case_registration = registration(case_id)
    validator = case_registration.get("jury_evidence_receipts")
    if case_id == "CA-PILOT-057" and not validator:
        return False
    if validator and not handler(case_registration, "jury_evidence_receipts")(state, journal_events, expected_jurors):
        return False
    summaries = flags.get("jury_votes")
    if not isinstance(summaries, list) or len(summaries) != len(roles):
        return False
    public = {}
    for summary in summaries:
        if not isinstance(summary, dict) or type(summary.get("juror")) is not int:
            return False
        public[f"R_JUROR_{summary['juror']}"] = summary
    if set(public) != roles:
        return False
    decisions = {count: set() for count in counts}
    for role, receipt in votes.items():
        if not isinstance(receipt, dict):
            return False
        ballot = receipt.get("ballot")
        packet = receipt.get("input")
        if not isinstance(ballot, dict) or set(ballot) != set(counts) or not isinstance(packet, dict):
            return False
        action = actions[role]
        analysis = action.get("analysis")
        if (packet.get("role") != role or packet.get("stage") != ballot_stage or packet != views[role]
                or accepted[role].get("context") != packet or accepted[role].get("accepted_response") != ballot
                or action.get("votes") != ballot or not isinstance(analysis, dict)
                or not receipt.get("input_sha256") == analysis.get("input_sha256") == _input_digest(packet)):
            return False
        for count, item in ballot.items():
            if not isinstance(item, dict) or set(item) != {"decision", "reason"}:
                return False
            choice = item["decision"]
            if (choice not in ("guilty", "not_guilty") or public[role].get(count) != choice
                    or not isinstance(item["reason"], str) or not item["reason"].strip()):
                return False
            decisions[count].add(choice)
        summary = public[role]
        if set(summary) != {"juror", "reason", *counts} or summary["reason"] != "; ".join(
            item["reason"] for item in ballot.values()
        ):
            return False
        if case_id == "CA-PILOT-056" and any(ballot[a]["decision"] == ballot[b]["decision"] == "guilty"
                                              for a, b in (("C01", "C02"), ("C03", "C04"))):
            return False
    expected = {k: next(iter(v)) if len(v) == 1 else "hung" for k, v in decisions.items()}
    return (flags.get("verdict_done") is True
            and expected == court.get("verdict") == flags.get("verdict") == verdict_events[0][1])
