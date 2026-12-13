"""Reconcile the two-round record by replaying actual accepted actions and receipts."""

from copy import deepcopy
from collections import Counter
from hashlib import sha256
import json

from ..case_service_v1.access import AccessRejected, require
from ..case_service_v1.trial import S, obj
from ..journal import canonical
from .court import CHARGE, JUDICIAL_TARGETS, JURY_STAGE, WarehouseCourt
from .trial import ballot_schema


CASE_ID = "CA-PILOT-059"
CALLBACK_ACTIONS = {*JUDICIAL_TARGETS, "issue_instructions", "examine",
                    "acknowledge_instructions", "acknowledge_argument", "vote_counts"}
RESULT_NAMES = dict(finalize_verdict="verdict", vote_counts="jury_vote",
                    offer_exhibit="exhibit_offered", file_motion="motion_filed")


def verify_journal_hashes(journal):
    head = "0" * 64
    for n, entry in enumerate(journal, 1):
        raw = {key: value for key, value in entry.items() if key != "hash"}
        expected = sha256((head + canonical(raw)).encode()).hexdigest()
        require((entry["seq"], entry["prev_hash"], entry["hash"]) == (n, head, expected),
                "The actual native journal hash or sequence differs.")
        head = expected


def replay_actions(world, extension):
    """Use the actual callback captured for each accepted action."""
    stored = extension["court_state"]
    requests = extension["model_requests"]
    links = stored["callback_links"]
    court = WarehouseCourt(world.case)
    consumed = []
    for entry in stored["events"]:
        if entry["kind"] == "candidate_rejected":
            require(entry["actor"] == "R_DEFENSE" and entry["audience"] == ["R_DEFENSE"],
                    "An invalid action crossed its private feedback boundary.")
            court.emit("candidate_rejected", entry["actor"], entry["data"], set(entry["audience"]))
            continue
        if entry["kind"] != "accepted_action":
            continue
        data = entry["data"]
        actor, kind, eid = entry["actor"], data["action"], entry["event_id"]
        if kind in CALLBACK_ACTIONS:
            index = links[eid]
            require(type(index) is int and 0 <= index < len(requests), "The action's actual callback is absent.")
            consumed.append(index)
            request = requests[index]
            if kind == "examine":
                def reader(packet):
                    reply = request["accepted_response"]
                    require((request["role"], request["tag"], request["schema"], request["context"])
                            == (packet["role_id"], "source_reader",
                                obj(fact_ids={"type": "array", "items": S}), packet),
                            "The actual witness reply lacks its exact own-source packet.")
                    court.reader_request_index = index
                    return deepcopy(reply)

                court.reader_provider = reader
            else:
                if kind == "vote_counts":
                    require(request["schema"] == ballot_schema(court.verdict_choices()),
                            "A juror did not actually receive all lawful choices.")
                court.pending_callback = (index, request)
        try:
            court.act(court.session(actor), data)
        finally:
            court.pending_callback = None
    require(consumed == sorted(set(consumed)), "Callbacks were reused or accepted out of sequence.")
    require(court.s == stored, "The court record differs from the replay of the original accepted actions and replies.")
    return court


def projected_native_events(court):
    """Reconstruct the native journal projection from the replayed court events."""
    def row(kind, actor, stage, audience, text="", references=(), meta=None):
        return dict(kind=kind, actor=actor, stage_id=stage, text=text, references=list(references),
                    meta=meta if meta is not None else {}, audience=audience)

    artifact_versions = Counter()
    for event in court.s["events"]:
        kind, actor, stage, data, audience = (event[k] for k in ("kind", "actor", "stage", "data", "audience"))
        source = event["event_id"]
        if kind == "accepted_action":
            action = data["action"]
            target = data.get("target")
            refs = [*data.get("documents", []), *data.get("law_ids", [])]
            yield row("action", actor, stage, audience, data.get("reason", ""), refs,
                      dict(action=action, parameters=data))
            if action == "read_document":
                yield row(action, actor, stage, audience, court.access.paths[target].read_text(encoding="utf8"),
                          [target], dict(tool=action, doc_id=target))
            elif action == "read_law":
                yield row(action, actor, stage, audience, court.access.laws[target]["text"],
                          [target], dict(tool=action, legal_id=target))
            elif action == "write_artifact":
                artifact_versions[target] += 1
                yield row("artifact_written", actor, stage, audience, data["reason"], refs,
                          dict(filename=target, version=artifact_versions[target]))
        elif kind == "stage_entered":
            yield row(kind, actor, data["stage_id"], audience, meta=dict(source_event=source))
        elif kind == "examine":
            exam = court.s["exams"][data["exam_id"]]
            exam_id = exam["exam_id"]
            yield row("question", actor, stage, audience, exam["question"], exam["documents"],
                      dict(witness=exam["witness"], exam_id=exam_id))
            yield row("testimony", exam["witness"], stage, audience,
                      "\n".join(fact["text"] for fact in data["facts"]),
                      [fact["fact_id"] for fact in data["facts"]],
                      dict(exam_id=exam_id, callback_input=exam["callback_input"]))
        else:
            yield row(RESULT_NAMES.get(kind, kind), actor, stage, audience, json.dumps(data, ensure_ascii=False),
                      meta=dict(source_kind=kind, result=data, source_event=source))


def verify_projection(court, journal, stages):
    expected = list(projected_native_events(court))
    require(len(expected) == len(journal), "The decision journal omitted or added events.")
    for n, (native, recorded) in enumerate(zip(expected, journal), 1):
        require(all(recorded[key] == val for key, val in native.items())
                and recorded["event_id"] == f"E{n:05}"
                and recorded["round"] == stages[native["stage_id"]]["round"],
                "A native action, recipient, ruling or reply differs from the replayed record.")


def final_ballots(court, state, extension, record):
    roles = sorted(court.jurors)
    actual = court.s["votes"]
    require(set(actual) == set(roles) and len(roles) == 12, "Each of the twelve seats must vote once.")
    views = {role: actual[role]["input"] for role in roles}
    require(views == extension["juror_views"], "The saved juror input differs from the received ballot packet.")
    requests = extension["model_requests"]
    projected = [dict(juror=int(role.rsplit("_", 1)[1]), C01=actual[role]["ballot"][CHARGE]["decision"],
                      reason=actual[role]["ballot"][CHARGE]["reason"]) for role in roles]
    distinct = {entry[CHARGE] for entry in projected}
    verdict = {CHARGE: next(iter(distinct)) if len(distinct) == 1 else "hung"}
    flags = state["flags"]
    require(flags["verdict_done"] is True and projected == flags["jury_votes"]
            and verdict == flags["verdict"] == court.s["verdict"], "The result must follow the actual C01 ballots.")
    if record is not None:
        require(record["verdict"] == verdict and record["votes"] == projected
                and record["instructions"] == court.s["instructions"]
                and record["admitted_evidence"] == court.jury_evidence()
                and record["arguments"] == court.jury_arguments()
                and record["instruction_receipts"] == court.s["instruction_receipts"],
                "The export does not contain the actual result and received evidence, argument and directions.")
        entries = record["juror_inputs"]
        require(len(entries) == len(roles) and {row["juror"] for row in entries} == {p["juror"] for p in projected},
                "The exported roster is incomplete or has duplicate seats.")
        for row in entries:
            role = f"R_JUROR_{row['juror']}"
            ballot = actual[role]
            require((row["context"], row["input_sha256"], row["count_vote"])
                    == (ballot["input"], ballot["input_sha256"], ballot["ballot"])
                    and row["provider_requests"] == [req for req in requests if req["role"] == role],
                    "A seat's exported input or response differs from the original receipt.")
    return verdict


def reconcile(world, state, journal, record=None):
    extension = state["case_extension"]
    require(extension["case_id"] == world.manifest["case_id"] == CASE_ID
            and not state["flags"].get("termination_reason"), "Case 059 ends at the second-round jury.")
    require(state["stage"] == "done" and state["round"] == 2
            and state["completed_stages"] == world.execution_policy["ordered_stages"],
            "Both rounds and the final jury phase must be complete.")
    verify_journal_hashes(journal)
    court = replay_actions(world, extension)
    require(court.stage["stage_id"] == JURY_STAGE, "The final stage differs from the declared jury phase.")
    verify_projection(court, journal, world.stage_by_id)
    return final_ballots(court, state, extension, record)


def completion_if_terminated(world, state, events):
    return None


def normal_completion(world, state, events):
    try:
        reconcile(world, state, events)
        return True
    except (AccessRejected, KeyError, ValueError, TypeError, AttributeError, IndexError, StopIteration):
        return False
