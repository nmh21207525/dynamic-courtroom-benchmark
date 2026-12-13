"""Connect the case-controlled phases to the common runner and journal."""

from copy import deepcopy
import json

from .. import llm
from ..case_service_v1.access import require
from ..case_service_v1.engine import SourceEngine
from .court import WarehouseCourt
from .record import reconcile
from .trial import WarehouseTrial


class WarehouseEngine(SourceEngine):
    def __init__(self, world, state, journal, **options):
        super().__init__(world, state, journal, **options)
        saved = self.court.s if state.d.get("case_extension") else None
        self.court = WarehouseCourt(world.case)
        if saved is not None:
            self.court.s = saved
            self.court.rebind()

    def configure_profile(self, profile):
        require(profile in {None, "reference", "weak"}, "Unknown development profile.")
        self.profile = profile
        self.trial = WarehouseTrial(self)
        for key in ("documents", "laws", "history", "rejections"):
            if key in self.saved_policy:
                setattr(self.trial, key, deepcopy(self.saved_policy[key]))
        if any(getattr(provider, "is_test_double", False) for provider in (self.defense, self.env, self.judge)):
            self.state.d["flags"]["injected_backend_fixture"] = True

    def append(self, kind, actor, stage, text="", references=(), meta=None, audience=()):
        # Write the grade interface's canonical event names before they are hashed.
        if kind == "tool_result":
            kind = meta["tool"]
        elif kind == "artifact":
            kind = "artifact_written"
            filename = meta["filename"]
            previous = sum(event["kind"] == kind and event["meta"]["filename"] == filename
                           for event in self.journal.entries)
            meta = dict(meta, version=previous + 1)
        return super().append(kind, actor, stage, text, references, meta, audience)

    def sync(self, completed):
        super().sync(completed)
        if self.court.s["verdict"] is None:
            return
        path = self.run / "jury_record.json"
        record = json.loads(path.read_bytes())
        record.update(verdict=self.court.s["verdict"], votes=self.state.d["flags"]["jury_votes"],
                      instruction_receipts=self.court.s["instruction_receipts"])
        reconcile(self.world, self.state.d, self.journal.entries, record)
        llm.atomic(path, record)
