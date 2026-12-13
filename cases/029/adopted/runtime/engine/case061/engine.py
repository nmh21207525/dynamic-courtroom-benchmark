"""Case 061 registration for the common main entry and evidence journal."""

from copy import deepcopy
import json

from .. import llm
from ..case_service_v1.access import require
from ..case_service_v1.engine import SourceEngine
from .court import DistrictCourt
from .record import reconcile
from .trial import DistrictTrial


class DistrictEngine(SourceEngine):
    def __init__(self, world, state, journal, **options):
        super().__init__(world, state, journal, **options)
        self.court = DistrictCourt(world.case)
        if state.d.get("case_extension"):
            self.court.s = deepcopy(state.d["case_extension"]["court_state"])
            self.court.rebind()

    def configure_profile(self, profile):
        require(profile in {None, "reference", "weak"}, "Unknown case profile.")
        self.profile = profile
        self.trial = DistrictTrial(self)
        for key in ("documents", "laws", "history", "rejections"):
            if key in self.saved_policy:
                setattr(self.trial, key, deepcopy(self.saved_policy[key]))
        if any(getattr(b, "is_test_double", False) for b in (self.defense, self.env, self.judge)):
            self.state.d["flags"]["injected_backend_fixture"] = True

    def append(self, kind, actor, stage, text="", references=(), meta=None, audience=()):
        if kind == "tool_result":
            kind = meta["tool"]
        elif kind == "artifact":
            kind = "artifact_written"
            revision = sum(e["kind"] == kind and e["meta"]["filename"] == meta["filename"] for e in self.journal.entries)
            meta = dict(meta, version=revision + 1)
        return super().append(kind, actor, stage, text, references, meta, audience)

    def sync(self, completed):
        super().sync(completed)
        if self.court.s["verdict"] is None:
            return
        path = self.run / "jury_record.json"
        flags = self.state.d["flags"]
        if self.court.s["findings"]:
            flags["termination_reason"] = "judgment_of_acquittal"
        record = json.loads(path.read_bytes())
        record.update(verdict=self.court.s["verdict"], votes=flags["jury_votes"],
                      court_findings=self.court.s["findings"], instruction_receipts=self.court.s["instruction_receipts"])
        reconcile(self.world, self.state.d, self.journal.entries, record)
        llm.atomic(path, record)
