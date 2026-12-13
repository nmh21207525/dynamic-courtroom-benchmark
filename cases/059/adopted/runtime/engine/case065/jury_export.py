"""Verify the independently saved export against the exact courtroom record."""

from pathlib import Path

from ..journal import Journal
from ..registry import resolve_case
from ..world import World
from .record import reconcile


def verify_export(run, state, record, expected_jurors):
    try:
        world = World(resolve_case("CA-PILOT-065") / "world")
        seats = {int(role.rsplit("_",1)[1]) for role in world.case_extension["case_rules"]["jurors"]}
        path = Path(run) / "author_events.jsonl"
        if seats != set(expected_jurors) or not path.is_file():
            return False
        journal = Journal(path)
        if not journal.verify() or not world.execution_completion(state,journal.entries)["complete"]:
            return False
        reconcile(world,state,journal.entries,record)
        return True
    except (AttributeError,IndexError,KeyError,OSError,TypeError,ValueError):
        return False
