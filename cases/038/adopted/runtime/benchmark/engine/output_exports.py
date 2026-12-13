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

def finalize_jury_record(run, state, *, mock=False, expected_jurors=frozenset()):
    """Publish final/paused status without manufacturing unobserved evidence."""
    if state.get('case_extension', {}).get('case_id') == 'CA-PILOT-038':
        from .case038.output_exports import finalize_jury_record as native_finalize
        from .journal import Journal
        return native_finalize(run, state, mock=mock, expected_jurors=expected_jurors, expected_case='CA-PILOT-038', journal_events=Journal(Path(run)/'author_events.jsonl').entries)
    path = Path(run) / 'jury_record.json'
    data = _load(path)
    flags = state.get('flags', {})
    entries = data.get('juror_inputs', [])
    entries = entries if isinstance(entries, list) else []
    if mock or flags.get('injected_backend_fixture'):
        status = 'offline_placeholder'
    elif state.get('case_extension', {}).get('case_id') in {'CA-PILOT-069', 'CA-PILOT-070'} and flags.get('verdict_done'):
        from .case_service_v1.jury_reconciliation import reconciled_jury_outcome
        from .journal import Journal
        case_id = state['case_extension']['case_id']
        journal = Journal(Path(run) / 'author_events.jsonl')
        verified = (journal.verify() and reconciled_jury_outcome(case_id, state, expected_jurors, journal.entries)
                    and _complete_panel(entries, expected_jurors, data, state)
                    and all(data.get(key) == entry['context'].get(field) for entry in entries
                            for key, field in (('admitted_evidence', 'evidence'), ('arguments', 'arguments'),
                                                ('instructions', 'instructions'))))
        status = 'complete' if verified else 'input_export_unavailable'
    elif flags.get('termination_reason') == 'judgment_of_acquittal':
        from .case063.jury_export import verify_disposition
        verified = verify_disposition(run, state, data, expected_jurors, judicial=True)
        status = 'not_convened_judgment_of_acquittal' if verified else 'input_export_unavailable'
    elif flags.get('verdict_done'):
        from .case063.jury_export import verify_disposition
        verified = (verify_disposition(run, state, data, expected_jurors)
                    and _complete_panel(entries, expected_jurors, data, state))
        status = 'complete' if verified else 'input_export_unavailable'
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
    if status == 'input_export_unavailable':
        data.update(verdict=None, votes=[])
        data['note'] = 'The reported disposition did not match the accepted case record.'
    elif flags.get('jury_votes') is not None:
        data['votes'] = flags['jury_votes']
    else:
        data.setdefault('votes', [])
    if not entries and status != 'input_export_unavailable':
        data['note'] = 'No accepted real juror-model input was saved. Null means unavailable; a complete author record is not a substitute. Mock votes are procedural fixtures.'
    _save(path, data)
    return path

FINAL_JURY_COUNTS = {"CA-PILOT-038": ("C01", "C02")}
