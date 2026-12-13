"""Final export check for the verified single-panel proceeding."""

from ..case_service_v1.access import AccessRejected
from ..journal import Journal
from ..registry import resolve_case
from ..world import World
from .record import CASE_ID, reconcile


def verify_export(run, state, record, expected_jurors):
    try:
        world = World(resolve_case(CASE_ID) / "world")
        seats = {int(role.rsplit("_", 1)[1]) for role in world.case_extension["case_rules"]["jurors"]}
        if seats != expected_jurors:
            return False
        journal = Journal(run / "author_events.jsonl")
        return bool(reconcile(world, state, journal.entries, record))
    except (OSError, AccessRejected, KeyError, TypeError, ValueError, AttributeError, IndexError, StopIteration):
        return False
