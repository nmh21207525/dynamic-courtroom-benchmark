"""Register the case adapter through the shared run and journal classes."""

from copy import deepcopy
import json

from ..case_service_v1.access import require
from ..case_service_v1.engine import SourceEngine
from .access import JUDGE
from .court import SummonsCourt
from .trial import SummonsTrial


class SummonsEngine(SourceEngine):
    def __init__(self, world, state, journal, **options):
        super().__init__(world, state, journal, **options)
        saved = self.court.s if state.d.get("case_extension") else None
        self.court = SummonsCourt(world.case)
        if saved is not None:
            self.court.s = saved
            self.court.rebind()

    def configure_profile(self, profile):
        require(profile in {None, "reference", "weak"}, "Select a registered development profile.")
        self.profile = profile
        self.trial = SummonsTrial(self)
        for name in ("documents", "laws", "history", "rejections"):
            if name in self.saved_policy:
                setattr(self.trial, name, deepcopy(self.saved_policy[name]))
        if any(getattr(backend, "is_test_double", False) for backend in (self.defense, self.env, self.judge)):
            self.state.d["flags"]["injected_backend_fixture"] = True

    def export(self):
        super().export()
        terminal = self.court.s["terminal_order"]
        if terminal and not any(row["kind"] == "verdict" for row in self.journal.entries):
            stage = terminal["stage_id"]
            self.append("court_terminated", JUDGE, stage, meta={"result": terminal})
            self.append("verdict", JUDGE, stage, json.dumps(self.court.s["verdict"], ensure_ascii=False),
                        meta={"outcome": self.court.s["verdict"], "judicial_disposition": terminal})

    def sync(self, completed):
        super().sync(completed)
        court = self.court.s
        if court["verdict"] is None:
            return
        path = self.run / "jury_record.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record.update(judicially_decided_counts=deepcopy(court["closed_counts"]),
                      instruction_receipts=deepcopy(court["instruction_receipts"]))
        if court["terminal_order"]:
            self.state.d["flags"].update(termination_reason="judgment_of_acquittal",
                                         court_termination=deepcopy(court["terminal_order"]))
            record.update(status="court_terminated", juror_inputs=[], admitted_evidence=None, arguments=None, instructions=None)
        else:
            live = set(self.court.live_counts())
            record["admitted_evidence"] = [row for row in record["admitted_evidence"] if row["charge_id"] in live]
            record["instructions"] = [row for row in court["instructions"]
                                      if live.intersection(row["charge_ids"])]
        path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
