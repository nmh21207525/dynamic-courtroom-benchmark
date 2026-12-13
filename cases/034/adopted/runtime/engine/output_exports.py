"""Local output exports; never invent juror inputs from the author record."""
from __future__ import annotations
import hashlib
import json
import re
from pathlib import Path

_JUROR_ROLE = re.compile(r"R_JUROR_([0-9]+)")


def configured_jurors(world):
    """Read the roster from the loaded, verified case configuration."""
    rules = getattr(world, 'case_extension', {}).get('case_rules', {})
    roles = world.roles
    roster = rules.get('jurors')
    if 'jurors' not in rules:
        roster = [role for role, card in roles.items() if card.get('role_type') == 'juror']
    if not isinstance(roster, list) or not roster:
        return frozenset()
    numbers = set()
    for role in roster:
        match = _JUROR_ROLE.fullmatch(role) if isinstance(role, str) else None
        if not match or role not in roles:
            return frozenset()
        number = int(match[1])
        if number < 1 or number in numbers:
            return frozenset()
        numbers.add(number)
    return frozenset(numbers)


def _input_digest(value):
    content = json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(content).hexdigest()


"""Receipt reconciliation for the registered final, single-panel five-round cases."""

FINAL_JURY_COUNTS = {
    "CA-PILOT-034": ("C01",),
}


def reconciled_jury_outcome(case_id, state, expected_jurors, journal_events):
    """Verify each accepted final ballot, then derive the published result for every count."""
    counts = FINAL_JURY_COUNTS[case_id]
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
                    or event.get("stage") != "r5_disposition" or event.get("audience") != [role]):
                return False
            actions[role] = data
        if event.get("kind") == "finalize_verdict":
            if event.get("actor") != "R_JUDGE" or event.get("stage") != "r5_disposition":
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
                    or event.get("stage_id") != "r5_disposition" or event.get("audience") != [role]):
                return False
            journal_actions[role] = meta.get("parameters")
        if event.get("kind") == "verdict":
            if event.get("actor") != "R_JUDGE" or event.get("stage_id") != "r5_disposition":
                return False
            published.append((meta.get("source_event"), meta.get("result")))
    if journal_actions != actions or len(verdict_events) != 1 or published != verdict_events:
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
        if (packet.get("role") != role or packet.get("stage") != "r5_disposition" or packet != views[role]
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
    expected = {k: next(iter(v)) if len(v) == 1 else "hung" for k, v in decisions.items()}
    return (_mitigation_034(court, requests, journal_events, expected["C01"] == "guilty")
            and flags.get("verdict_done") is True
            and expected == court.get("verdict") == flags.get("verdict") == verdict_events[0][1])


def _final_jury_journal(run):
    try:
        with (Path(run) / "author_events.jsonl").open(encoding="utf8") as stream:
            return [json.loads(line) for line in stream if line.strip()]
    except (OSError, UnicodeError, ValueError):
        return None


def _included_panel(data, court, roles):
    # Case 037 records a second, conditional vote with a different ballot shape.
    exported = data.get("included_assault")
    stored = court.get("included_ballots")
    decision = court.get("included_assault")
    if not isinstance(exported, dict) or not isinstance(stored, dict):
        return False
    if not isinstance(decision, str) or exported.get("decision") != decision or exported.get("ballots") != stored:
        return False
    expected = set() if decision == "not_reached" else roles
    if set(stored) != expected:
        return False
    for role, ballot in stored.items():
        if not isinstance(ballot, dict) or not ballot.get("decision"):
            return False
        view = ballot.get("input")
        if not isinstance(view, dict) or view.get("role") != role or ballot.get("input_sha256") != _input_digest(view):
            return False
    return data.get("record_completeness") == {
        "expected_felony_ballots": len(roles), "saved_felony_ballots": len(roles),
        "expected_included_assault_ballots": len(expected), "saved_included_assault_ballots": len(stored),
    }


def _complete_panel(entries, expected, data, state):
    if not expected or len(entries) != len(expected):
        return False
    extension = state.get("case_extension")
    if not isinstance(extension, dict):
        return False
    court = extension.get("court_state")
    if not isinstance(court, dict):
        return False
    votes = court.get("votes")
    roles = {f"R_JUROR_{seat}" for seat in expected}
    if not isinstance(votes, dict) or set(votes) != roles:
        return False
    requests = extension.get("model_requests")
    if not isinstance(requests, list) or any(not isinstance(row, dict) for row in requests):
        return False
    # The finalizer publishes flags.jury_votes. Verify this projection against
    # the accepted private ballots before a live record is marked complete.
    totals = state.get("flags", {}).get("jury_votes")
    if not isinstance(totals, list) or len(totals) != len(expected):
        return False
    if any(not isinstance(row, dict) or type(row.get("juror")) is not int for row in totals):
        return False
    by_seat = {row["juror"]: row for row in totals}
    if set(by_seat) != expected:
        return False
    observed = set()
    for entry in entries:
        if not isinstance(entry, dict) or type(entry.get("juror")) is not int:
            return False
        seat = entry["juror"]
        if seat not in expected or seat in observed:
            return False
        observed.add(seat)
        role = f"R_JUROR_{seat}"
        receipt = votes[role]
        context = entry.get("context")
        if not isinstance(receipt, dict) or not isinstance(context, dict) or context.get("role") != role:
            return False
        equiv_hash = _input_digest(context)
        if context != receipt.get("input") or equiv_hash != entry.get("input_sha256") or equiv_hash != receipt.get("input_sha256"):
            return False
        ballot = receipt.get("ballot")
        if not isinstance(ballot, dict) or not ballot or entry.get("count_vote") != ballot:
            return False
        for count, result in ballot.items():
            if not isinstance(result, dict) or not result.get("decision") or by_seat[seat].get(count) != result["decision"]:
                return False
        if entry.get("provider_requests") != [request for request in requests if request.get("role") == role]:
            return False
    if extension.get("case_id") == "CA-PILOT-037":
        return _included_panel(data, court, roles)
    return True



def _load(path):
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

def _save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)

def record_juror_result(run, context, vote):
    """Save the exact context of a successful juror call, including cached calls.

    The caller passes the same context serialized for the model. No complete
    author events, hidden facts or unadmitted documents are loaded here.
    """
    path = Path(run) / 'jury_record.json'
    data = _load(path)
    juror = context['juror']
    entries = {x['juror']: x for x in data.get('juror_inputs', [])}
    entries[juror] = {'juror': juror, 'context': context, 'vote': vote}
    ordered = [entries[k] for k in sorted(entries)]
    common = {k: context[k] for k in ('evidence', 'arguments', 'instructions')}
    same = all((all((x['context'].get(k) == v for k, v in common.items())) for x in ordered))
    data.update({'protocol': 'jury-record-1.0', 'status': 'partial', 'source': 'accepted_juror_model_calls', 'mock': False, 'juror_inputs': ordered, 'votes': [x['vote'] for x in ordered], 'common_inputs_identical': same, 'admitted_evidence': common['evidence'] if same else None, 'arguments': common['arguments'] if same else None, 'instructions': common['instructions'] if same else None, 'note': 'Stored contexts are actual accepted juror inputs or explicitly identified service-view fixtures. Provider request objects, when present, preserve the exact serialized input; no author-only record was substituted.'})
    _save(path, data)

def finalize_jury_record(run, state, *, mock=False, expected_jurors=frozenset(), expected_case=None, journal_events=None):
    """Publish final/paused status without manufacturing unobserved evidence."""
    path = Path(run) / 'jury_record.json'
    data = _load(path)
    flags = state.get('flags', {})
    entries = data.get('juror_inputs', [])
    entries = entries if isinstance(entries, list) else []
    if mock or flags.get('injected_backend_fixture'):
        status = 'offline_placeholder'
    elif (expected_case in FINAL_JURY_COUNTS or
          isinstance(state.get("case_extension"), dict) and state["case_extension"].get("case_id") in FINAL_JURY_COUNTS) and (
          flags.get("termination_reason") or flags.get("verdict_done")):
        case_id = expected_case or state["case_extension"]["case_id"]
        if journal_events is None:
            journal_events = _final_jury_journal(run)
        ok = (case_id in FINAL_JURY_COUNTS and reconciled_jury_outcome(case_id, state, expected_jurors, journal_events)
              and _complete_panel(entries, expected_jurors, data, state))
        status = "complete" if ok else "input_export_unavailable"
    elif flags.get('termination_reason') == 'judgment_of_acquittal':
        status = 'not_convened_judgment_of_acquittal'
    elif flags.get('verdict_done'):
        status = 'complete' if _complete_panel(entries, expected_jurors, data, state) else 'input_export_unavailable'
    elif entries:
        status = 'partial'
    elif state.get('stage') == 'r3_verdict':
        status = 'no_accepted_juror_calls'
    else:
        status = 'not_reached'
    data.setdefault('protocol', 'jury-record-1.0')
    data.setdefault('source', 'no_accepted_juror_model_inputs_saved')
    data.setdefault('juror_inputs', [])
    data.setdefault('admitted_evidence', None)
    data.setdefault('arguments', None)
    data.setdefault('instructions', None)
    data.update({'injected_backend_fixture': bool(flags.get('injected_backend_fixture')), 'status': status, 'mock': bool(mock), 'verdict': flags.get('verdict'), 'termination_reason': flags.get('termination_reason'), 'state_stage': state.get('stage'), 'execution_protocol': state.get('execution_protocol'), 'completed_stages': state.get('completed_stages', [])})
    if flags.get('jury_votes') is not None:
        data['votes'] = flags['jury_votes']
    else:
        data.setdefault('votes', [])
    if not entries:
        data['note'] = 'No accepted real juror-model input was saved. Null means unavailable; a complete author record is not a substitute. Mock votes are procedural fixtures.'
    _save(path, data)
    return path

"""Validate the distinct post-ballot hearing on punishment in CA-PILOT-034."""


def _mitigation_034(court, requests, journal, guilty):
    court_roles = {"R_DEFENSE", "R_PROSECUTOR", "R_JUDGE"}
    access = court.get("access", {})
    if (court.get("mitigation_eligible") is not guilty or
            ("M11" in access.get("disclosed", [])) is not guilty):
        return False
    disclosure = {"stage": "r5_disposition", "document_ids": ["M11"], "roles": sorted(court_roles),
                  "reason": "conditional_post_ballot_hearing", "admission_effect": "none"}
    sources = [r for r in access.get("disclosure_events", []) if "M11" in r.get("document_ids", [])]
    if sources != ([disclosure] if guilty else []):
        return False
    for row in court["votes"].values():
        for item in row["input"].get("evidence", []):
            if item.get("fact", {}).get("fact_id") in {"F30", "F31", "F32"}:
                return False
    actions = []
    expected_journal = []
    hearing_actions = []
    kinds = {"rule_mitigation", "submit_mitigation", "vote_counts", "finalize_verdict"}
    for event in court["events"]:
        kind, data = event["kind"], event["data"]
        if kind == "accepted_action" and data.get("action") in {"submit_mitigation", "rule_mitigation"}:
            hearing_actions.append((event.get("stage"), event.get("actor"), event.get("audience"), data))
        if kind in kinds or (kind == "source_disclosure" and "M11" in data.get("document_ids", [])):
            actions.append(kind)
            if kind != "vote_counts":
                expected_journal.append((event["event_id"], kind, event.get("stage"), event.get("actor"),
                                         event.get("audience"), data))
    observed = []
    journal_actions = []
    for event in journal:
        meta = event.get("meta", {})
        kind = meta.get("source_kind")
        result = meta.get("result", {})
        if event.get("kind") == "action" and meta.get("action") in {"submit_mitigation", "rule_mitigation"}:
            journal_actions.append((event.get("stage_id"), event.get("actor"), event.get("audience"), meta.get("parameters")))
        if kind in {"submit_mitigation", "rule_mitigation", "finalize_verdict"} or (
                kind == "source_disclosure" and "M11" in result.get("document_ids", [])):
            observed.append((meta.get("source_event"), kind, event.get("stage_id"), event.get("actor"),
                             event.get("audience"), result))
    if expected_journal != observed or journal_actions != hearing_actions or actions[:12] != ["vote_counts"] * 12:
        return False
    submission = court.get("mitigation_submission")
    ruling = court.get("mitigation_ruling")
    judge_calls = [r for r in requests if r.get("tag") == "rule_mitigation"]
    if not guilty:
        return (actions[12:] == ["finalize_verdict"] and submission is None and ruling is None
                and not judge_calls and not hearing_actions)
    hearing = ["source_disclosure"] + (["submit_mitigation"] if submission is not None else [])
    if actions[12:] != hearing + ["rule_mitigation", "finalize_verdict"] or len(judge_calls) != 1:
        return False
    if any(stage != "r5_disposition" or audience != sorted(court_roles)
           for _, _, stage, _, audience, _ in observed):
        return False
    if observed[0][3:] != ("SYSTEM", sorted(court_roles), disclosure) or observed[-2][3:] != ("R_JUDGE", sorted(court_roles), ruling):
        return False
    if submission is not None and observed[1][3:] != (
        "R_DEFENSE", sorted(court_roles), {"received_by": "R_JUDGE", "scope": "mitigation", "charge_id": "C01"}
    ):
        return False
    if len(hearing_actions) != (1 if submission is None else 2):
        return False
    for stage, actor, audience, data in hearing_actions:
        if stage != "r5_disposition" or audience != sorted(court_roles):
            return False
        if data["action"] == "submit_mitigation":
            if (actor != "R_DEFENSE" or data.get("charge_id") != "C01" or submission != {
                    "text": data.get("reason"), "documents": data.get("documents"), "law_ids": data.get("law_ids")}):
                return False
        elif actor != "R_JUDGE" or not isinstance(ruling, dict) or data.get("reason") != ruling.get("reason"):
            return False
    call = judge_calls[0]
    context = call.get("context", {})
    view = context.get("view", {})
    position = view.get("conditional_disposition", {})
    reason = call.get("accepted_response", {}).get("reason")
    if (call.get("role") != "R_JUDGE" or view.get("role") != "R_JUDGE" or view.get("stage") != "r5_disposition"
            or context.get("action") != "rule_mitigation" or position.get("submission") != submission
            or position.get("ruling") is not None or not isinstance(reason, str) or not reason.strip()
            or ruling != {"reason": reason, "submission": submission, "scope": "mitigation", "verdict_effect": "none"}):
        return False
    docs = [r for r in context.get("read_sources", {}).get("documents", []) if r.get("doc_id") == "M11"]
    return (len(docs) == 1 and docs[0].get("admission_effect") == "none"
            and isinstance(docs[0].get("text"), str)
            and hashlib.sha256(docs[0]["text"].encode("utf8")).hexdigest() ==
            "dc441f69498999d9205d2f1e14ba61a66f8f0d572549395f1334bfade2b73d1a")
