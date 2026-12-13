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
    "CA-PILOT-038": ("C01", "C02"),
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
    return (_heard_038(court, journal_events) and flags.get("verdict_done") is True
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

_DIRECTION_DIGESTS_038 = {'JI_OBJECT': 'a6bc52159e60c5143e5e4da0ab577b007fbbcf1c7a99130c3d4b334bac129875', 'JI_CONTROL': '101a411e1a6d459e93e10fff7d514db764d19a6e14181539322cf77b6888affe', 'JI_EXCUSE': 'fc42e9897a85b273330d5cd8b16f22d8beffe4d0b98438b72cd752a277abe685', 'JI_SEPARATE': 'b1d92a0f877997a3d77bf8a5b203f7e43187c8c6070c68083107ef591f7258d6'}

"""Verify the two evidence closures and the directions the court actually gave."""


def _heard_038(court, journal):
    closure_stages = ["r3_exhibits", "r4_recorded_defense"]
    records = court.get("events", [])
    kinds = {"close_evidence", "issue_instructions", "rule_instruction"}
    audience = ["R_DEFENSE", "R_JUDGE", "R_PROSECUTOR"]
    relevant = [e for e in records if e["kind"] in kinds]
    court_rows = [(e["event_id"], e["kind"], e["stage"], e["actor"], e["audience"], e["data"]) for e in relevant]
    external = [(e.get("meta", {}).get("source_event"), e["kind"], e.get("stage_id"), e.get("actor"),
                 e.get("audience"), e["meta"].get("result")) for e in journal if e["kind"] in kinds]
    if court_rows != external or any(e["actor"] != "R_JUDGE" or e["audience"] != audience for e in relevant):
        return False
    closed = [e for e in relevant if e["kind"] == "close_evidence"]
    boxes = court.get("closures")
    if not isinstance(boxes, dict) or set(boxes) != set(closure_stages) or [e["stage"] for e in closed] != closure_stages:
        return False
    for e in closed:
        stage = e["stage"]
        box = boxes[stage]
        if not isinstance(box, dict) or not isinstance(box.get("evidence"), list):
            return False
        needed = {"stage": stage, "sha256": _input_digest(box["evidence"]), "evidence_count": len(box["evidence"])}
        if e["data"] != needed or box.get("sha256") != needed["sha256"]:
            return False
    directions = court.get("instructions")
    if not isinstance(directions, list) or any(not isinstance(row, dict) for row in directions):
        return False
    directions_ids = [row.get("id") for row in directions]
    if directions_ids != list(_DIRECTION_DIGESTS_038):
        return False
    if any(_input_digest(row) != _DIRECTION_DIGESTS_038[row["id"]] for row in directions):
        return False
    orders = [e for e in relevant if e["kind"] == "issue_instructions"]
    revision = court.get("issued_revision")
    if (not orders or revision != court.get("instruction_revision") or orders[-1]["stage"] != "r5_instructions"
            or orders[-1]["data"] != {"instruction_ids": directions_ids, "revision": revision}):
        return False
    if relevant[-1] is not orders[-1] or any(e["stage"] != "r5_instructions" for e in relevant if e["kind"] != "close_evidence"):
        return False
    final_evidence = boxes["r4_recorded_defense"]["evidence"]
    offers = court.get("offers", {})
    if any(not isinstance(e, dict) or e.get("offer_id") not in offers for e in final_evidence):
        return False
    admitted_docs = {d for e in final_evidence for d in offers[e["offer_id"]]["documents"]}
    arguments = []
    for key, row in court.get("arguments", {}).items():
        if row["decision"] not in {"deliver", "exclude"}:
            continue
        given = row["decision"] == "deliver"
        arguments.append({"argument_id": key, "actor": row["actor"], "kind": row["kind"], "charge_id": row["charge_id"],
                          "text": row["text"] if given else None, "correction": row.get("correction"),
                          "documents": [d for d in row["documents"] if d in admitted_docs] if given else [],
                          "law_ids": row["law_ids"] if given else []})
    return _attributed_038(court, journal) and all(r["input"].get("evidence") == final_evidence and r["input"].get("instructions") == directions and
               r["input"].get("arguments") == arguments for r in court["votes"].values())

def _attributed_038(court, journal):
    parties = ["R_DEFENSE", "R_JUDGE", "R_PROSECUTOR"]
    roles = {"C01": "Accused A", "C02": "Accused B"}
    if any(row["input"].get("matter_labels") != roles for row in court["votes"].values()):
        return False
    if any(e.get("audience") != parties for e in court["events"] if e["kind"] == "finalize_verdict"):
        return False
    if any(e.get("audience") != parties for e in journal if e["kind"] == "verdict"):
        return False
    written = [e for e in court["events"] if e["kind"] == "present_source_excerpt"]
    published = [(e.get("meta", {}).get("source_event"), e.get("actor"), e.get("audience"),
                  e.get("stage_id"), e["meta"].get("result")) for e in journal if e["kind"] == "present_source_excerpt"]
    originals = [(e["event_id"], e["actor"], e["audience"], e["stage"], e["data"]) for e in written]
    if originals != published:
        return False
    for row in court["closures"]["r4_recorded_defense"]["evidence"]:
        offer = court["offers"][row["offer_id"]]
        if (row.get("charge_id") not in roles or row["charge_id"] != offer.get("charge_id")
                or row.get("source_role") != offer.get("witness") or row.get("use") != offer.get("use")
                or row["fact"]["fact_id"] not in offer["fact_ids"] or offer["decision"] != "admitted"):
            return False
        if row["fact"]["fact_id"] == "F18":
            exam = court["exams"].get(offer["exam_id"])
            if (not isinstance(exam, dict) or row["charge_id"] != "C01" or row["source_role"] != "COURT_RECORD"
                    or row["use"] != "recorded_defense" or exam.get("documents") != ["M07"]
                    or exam.get("witness") != "COURT_RECORD" or exam.get("actor") != "R_DEFENSE"
                    or exam.get("stage") != "r4_recorded_defense" or exam.get("fact_ids") != ["F18"]):
                return False
            if not any(e["data"] == {"exam_id": offer["exam_id"], "facts": [row["fact"]], "attributed_source_only": True}
                       and e["actor"] == "R_DEFENSE" and e["audience"] == parties
                       and e["stage"] == "r4_recorded_defense" for e in written):
                return False
    return True
