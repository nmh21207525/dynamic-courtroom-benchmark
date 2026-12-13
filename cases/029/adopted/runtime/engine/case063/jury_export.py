"""Reject a final export unless it agrees with accepted case 063 dispositions."""

from pathlib import Path

from ..case032.primitives import digest
from ..journal import Journal
from ..world import World, WorldError
from .access import CASE_ID
from .completion import rows


def keyed(items, field):
    found = {row[field]: row for row in items}
    if len(found) != len(items):
        raise ValueError("A final record contains duplicate seats or results.")
    return found


def actual_ballots(extension, journal, expected):
    court = extension["court_state"]
    native = court["votes"]
    assert set(native) == {f"R_JUROR_{index}" for index in expected}
    assert extension["juror_views"] == {role: vote["input"] for role, vote in native.items()}
    accepted = keyed([e for e in court["events"] if e["kind"] == "accepted_action"
                      and e["data"].get("action") == "vote_counts"], "actor")
    logged = keyed([e for e in rows(journal, "action", "r3_verdict")
                    if e["meta"].get("action") == "vote_counts"], "actor")
    if not set(accepted) == set(logged) == set(native):
        return None
    projection = {}
    for role, vote in native.items():
        entry, shown = accepted[role], logged[role]
        packet, ballot = vote["input"], vote["ballot"]
        if not (entry["audience"] == shown["audience"] == [role] and entry["stage"] == "r3_verdict"
                and entry["data"]["votes"] == shown["meta"]["parameters"]["votes"] == ballot
                and entry["data"]["analysis"]["input_sha256"] == vote["input_sha256"] == digest(packet)):
            return None
        seat = int(role.rsplit("_", 1)[1])
        projection[seat] = {"juror": seat, **{key: decision["decision"] for key, decision in ballot.items()},
                            "reason": "; ".join(row["reason"] for row in ballot.values())}
    return projection


def verify_disposition(run, state, data, roster, *, judicial=False):
    """Verify the bound run, its aggregate and the separate public projection."""
    path = Path(run) / "author_events.jsonl"
    if not path.is_file():
        return False
    try:
        world = World(Path(__file__).resolve().parents[2] / CASE_ID / "world")
        extension = state["case_extension"]
        flags = state["flags"]
        court = extension["court_state"]
        journal = Journal(path)
        if not (
            extension["case_id"] == CASE_ID and flags["verdict_done"] is True and journal.verify()
            and world.execution_completion(state, journal.entries)["complete"]
            and data.get("verdict") in (None, flags["verdict"])
            and data["judicially_decided_counts"] == court["closed_counts"]
            and data["instruction_receipts"] == court["instruction_receipts"]
        ):
            return False
        if judicial:
            return (
                flags.get("termination_reason") == "judgment_of_acquittal"
                and flags.get("court_termination") == court["terminal_order"]
                and not court["votes"] and not data["juror_inputs"] and not flags.get("jury_votes")
                and all(data[name] is None for name in ("admitted_evidence", "arguments", "instructions"))
            )
        if court["terminal_order"] or roster != set(range(1, 13)):
            return False
        projected = actual_ballots(extension, journal.entries, roster)
        seats = keyed(flags["jury_votes"], "juror")
        exports = keyed(data["juror_inputs"], "juror")
        if not (projected and projected == seats and set(exports) == roster):
            return False
        for i, exported in exports.items():
            role = f"R_JUROR_{i}"
            original = court["votes"][role]
            if not (exported["context"] == original["input"] and exported["input_sha256"] == original["input_sha256"]
                    and exported["count_vote"] == original["ballot"]
                    and exported["provider_requests"] == [r for r in extension["model_requests"] if r["role"] == role]
                    and data["admitted_evidence"] == original["input"]["evidence"]
                    and data["arguments"] == original["input"]["arguments"]
                    and data["instructions"] == original["input"]["instructions"]):
                return False
        return True
    except (OSError, WorldError, ValueError, KeyError, IndexError, TypeError, AssertionError, AttributeError):
        return False
