"""Register the scoped case with the unchanged shared runner and journal."""

from copy import deepcopy
import json

from ..case_service_v1.access import require
from ..case_service_v1.engine import SourceEngine
from .court import WatchCourt
from .record import reconcile
from .trial import WatchTrial


class WatchEngine(SourceEngine):
    def __init__(self, world, state, journal, **options):
        super().__init__(world, state, journal, **options)
        saved = self.court.s if state.d.get("case_extension") else None
        self.court = WatchCourt(world.case)
        if saved is not None:
            self.court.s = saved
            self.court.rebind()

    def configure_profile(self, profile):
        require(profile in {None,"reference","weak"},"Unknown development profile.")
        self.profile = profile
        self.trial = WatchTrial(self)
        for key in ("documents","laws","history","rejections"):
            if key in self.saved_policy:
                setattr(self.trial,key,deepcopy(self.saved_policy[key]))
        if any(getattr(provider,"is_test_double",False) for provider in (self.defense,self.env,self.judge)):
            self.state.d["flags"]["injected_backend_fixture"] = True

    def sync(self, completed):
        super().sync(completed)
        if self.court.s["verdict"] is None:
            return
        path = self.run / "jury_record.json"
        record = json.loads(path.read_bytes())
        disposition = self.court.s["verdict"]
        findings = {key: disposition[key] for key in self.court.findings}
        record.update(joint_charge_id="C01",individual_findings=findings,
                      instruction_receipts=self.court.s["instruction_receipts"],
                      ballot_kind="separate_individual_findings_on_one_charge",
                      verdict=disposition,votes=self.state.d["flags"]["jury_votes"])
        reconcile(self.world,self.state.d,self.journal.entries,record)
        path.write_text(json.dumps(record,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
