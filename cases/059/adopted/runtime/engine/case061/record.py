"""Reconcile verdicts with the accepted journal and actual received calls."""

from ..case_service_v1.access import require
from ..journal import Journal
from ..registry import resolve_case
from ..world import World
from .court import CALLBACK_TAGS, COUNT, FINAL_JURY, STATE_CLOSE, DistrictCourt
from .trial import scoped_reply


def replay(world, state, journal):
    extension = state["case_extension"]
    original = extension["court_state"]
    events = original["events"]
    require(extension["case_id"] == world.manifest["case_id"] and extension["event_cursor"] == len(events),
            "The court record has a different identity or an unreported tail.")
    accepted = [r for r in events if r["kind"] == "accepted_action"]
    actions = [r for r in journal if r["kind"] == "action"]
    require([(r["actor"], r["stage"], r["data"]) for r in accepted]
            == [(r["actor"], r["stage_id"], r["meta"]["parameters"]) for r in actions],
            "Accepted actions differ from the independent author journal.")
    required = {r["event_id"] for r in accepted if r["data"]["action"] in CALLBACK_TAGS}
    links = original["callback_links"]
    require(set(links) == required and len(set(links.values())) == len(links),
            "Each acted-on response needs its own recipient record.")
    calls = extension["model_requests"]
    restored = DistrictCourt(world.case)
    for event in events:
        if event["kind"] == "candidate_rejected":
            restored.emit(event["kind"], event["actor"], event["data"], event["audience"])
        if event["kind"] != "accepted_action":
            continue
        actor, data = event["actor"], event["data"]
        kind = data["action"]
        restored.callback = None
        if kind in CALLBACK_TAGS:
            index = links[event["event_id"]]
            require(type(index) is int and 0 <= index < len(calls), "Invalid model-request locator.")
            exchange = calls[index]
            recipient = data["target"] if kind == "examine" else actor
            require((exchange["role"], exchange["tag"]) == (recipient, CALLBACK_TAGS[kind]),
                    "The callback has a different recipient or purpose.")
            if kind == "examine":
                def reader(packet):
                    require(exchange["context"] == packet, "The witness did not receive the scoped passage and current question.")
                    restored.reader_index = index
                    return scoped_reply(restored, packet, exchange["accepted_response"])

                restored.reader_provider = reader
            else:
                restored.callback = (index, exchange)
        restored.act(restored.session(actor), data)
    require(restored.s == original, "A court result, source scope or recorded receipt differs from the replayed actions.")
    testimony = [r for r in journal if r["kind"] == "testimony"]
    require(len(testimony) == len(restored.s["exams"]), "Missing actual testimony entries.")
    for exam, row in zip(restored.s["exams"].values(), testimony):
        expected = "\n".join(restored.access.facts[f]["text"] for f in exam["fact_ids"])
        require((row["actor"], row["stage_id"], row["references"], row["text"], row["meta"]["exam_id"], row["meta"]["callback_input"])
                == (exam["witness"], exam["stage"], exam["fact_ids"], expected, exam["exam_id"], exam["callback_input"]),
                "The available testimony differs from the returned, attributed excerpts.")
    return restored


def reconcile(world, state, journal, exported=None):
    court = replay(world, state, journal)
    flags = state["flags"]
    votes = court.s["votes"]
    result = court.s["verdict"]
    require(set(result or ()) == {COUNT} and flags["verdict_done"] and flags["verdict"] == result and state["round"] == 2,
            "The summary differs from the count's actual disposition.")
    views = state["case_extension"]["juror_views"]
    require(views == {role: vote["input"] for role, vote in votes.items()}, "The final recipient views differ from the accepted ballots.")
    expected_votes = [dict(juror=int(role.rsplit("_", 1)[1]), C01=row["ballot"][COUNT]["decision"], reason=row["ballot"][COUNT]["reason"])
                      for role, row in sorted(votes.items())]
    require(flags["jury_votes"] == expected_votes, "The reported votes differ from the actual twelve responses.")
    if court.s["findings"]:
        require(not votes and not court.s["instructions"] and not court.s["instruction_receipts"]
                and court.stage["stage_id"] == STATE_CLOSE and flags["termination_reason"] == "judgment_of_acquittal",
                "The directed disposition has an incorrect jury or termination record.")
    else:
        verdict_entries = [r for r in journal if r["kind"] == "verdict"]
        require(len(verdict_entries) == 1 and verdict_entries[0]["stage_id"] == FINAL_JURY
                and verdict_entries[0]["meta"]["result"] == result and set(votes) == court.jurors,
                "The terminal panel record does not agree with the separate accepted ballots.")
    if exported is not None:
        body = dict(verdict=result, admitted_evidence=court.jury_evidence(), arguments=court.jury_arguments(),
                    instructions=court.s["instructions"], votes=expected_votes,
                    court_findings=court.s["findings"], instruction_receipts=court.s["instruction_receipts"])
        require(all(exported[key] == value for key, value in body.items()), "The independent export changed the received record.")
        entries = exported["juror_inputs"]
        recipients = {f"R_JUROR_{row['juror']}": row for row in entries}
        require(set(recipients) == set(votes) and len(recipients) == len(entries), "Unexpected, duplicated or missing recipients.")
        for role, vote in votes.items():
            entry = recipients[role]
            calls = [row for row in state["case_extension"]["model_requests"] if row["role"] == role]
            require((entry["context"], entry["input_sha256"], entry["count_vote"], entry["provider_requests"])
                    == (vote["input"], vote["input_sha256"], vote["ballot"], calls), "An exported seat has the wrong input, receipt or ballot.")
    return result


def normal_completion(world, state, events):
    try:
        reconcile(world, state, events)
        return True
    except (AttributeError, IndexError, KeyError, StopIteration, TypeError, ValueError):
        return False


def completion_if_terminated(world, state, events):
    if not state.get("case_extension", {}).get("court_state", {}).get("findings") or state.get("stage") != "done":
        return None
    ordered = world.execution_policy["ordered_stages"]
    expected = ordered[:ordered.index(STATE_CLOSE) + 1]
    visited = list(dict.fromkeys(r["stage_id"] for r in events if r["kind"] == "stage_entered"))
    rounds = sorted({world.stage_by_id[s]["round"] for s in visited if world.stage_by_id[s]["round"]})
    completed = state["completed_stages"]
    complete = visited == completed == expected and rounds == [1, 2] and normal_completion(world, state, events)
    return dict(protocol=world.execution_protocol, expected_rounds=[1, 2], visited_rounds=rounds,
                expected_stages=expected, visited_stages=visited, completed_stages=completed,
                missing_stages=[s for s in expected if s not in completed], complete=complete,
                terminal_disposition="court_findings" if complete else None)


def verify_export(run, state, record, seats):
    try:
        world = World(resolve_case("CA-PILOT-061") / "world")
        expected = {int(role.rsplit("_", 1)[1]) for role in world.case_extension["case_rules"]["jurors"]}
        path = run / "author_events.jsonl"
        if expected != set(seats) or not path.is_file():
            return False
        journal = Journal(path)
        if not journal.verify():
            return False
        reconcile(world, state, journal.entries, record)
        return world.execution_completion(state, journal.entries)["complete"]
    except (AttributeError, IndexError, KeyError, OSError, StopIteration, TypeError, ValueError):
        return False
