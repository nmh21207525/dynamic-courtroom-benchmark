"""Registered case bridge through the pinned common runner and journal."""
from __future__ import annotations

import copy
import json

from ..case_service_v1.access import require
from ..case_service_v1.engine import SourceEngine
from .court import InvestmentNotesCourt, JUDGE
from .trial import InvestmentNotesTrial


class InvestmentNotesEngine(SourceEngine):
    def __init__(self, world, state, journal, *, defense_backend=None, env_backend=None,
                 judge_backend=None, mock=False, seed=7, **unused):
        self.world, self.state, self.journal = world, state, journal
        self.run = journal.path.parent
        self.defense, self.env, self.judge = defense_backend, env_backend, judge_backend or env_backend
        self.mock, self.seed = mock, seed
        self.profile, self.trial = None, None
        self.court = InvestmentNotesCourt(world.case)
        saved = state.d.get("case_extension", {})
        if saved:
            require(saved.get("case_id") == world.manifest["case_id"], "Saved record belongs to another case.")
            self.court.s = copy.deepcopy(saved["court_state"])
            self.court.rebind()
        self.cursor = saved.get("event_cursor", 0)
        self.model_requests = copy.deepcopy(saved.get("model_requests", []))
        self.juror_views = copy.deepcopy(saved.get("juror_views", {}))
        self.saved_policy = saved.get("policy_state", {})
        state.d["execution_protocol"] = world.execution_protocol
        state.d.setdefault("completed_stages", [])
        state.d["stage"] = "done" if self.court.s["verdict"] else self.court.stage["stage_id"]
        state.d["round"] = self.court.stage["round"]

    def configure_profile(self, profile):
        require(profile in {None, "reference", "weak"}, "Unknown development profile.")
        self.profile = profile
        self.trial = InvestmentNotesTrial(self)
        for key in ("documents", "laws", "history", "rejections"):
            if key in self.saved_policy:
                setattr(self.trial, key, copy.deepcopy(self.saved_policy[key]))
        if any(getattr(backend, "is_test_double", False) for backend in (self.defense, self.env, self.judge)):
            self.state.d["flags"]["injected_backend_fixture"] = True

    def append(self, kind, actor, stage, text="", references=(), meta=None, audience=()):
        if kind == "action" and meta and meta.get("action") == "vote_counts":
            # Keep ballot content in the private jury record. The action stream also
            # feeds the separate legal-quality grader, which receives no ballots.
            parameters = {k: v for k, v in meta["parameters"].items() if k != "votes"}
            meta = {**meta, "parameters": parameters}
        return super().append(kind, actor, stage, text, references, meta, audience)

    def export(self):
        super().export()
        ending = self.court.s.get("termination")
        if ending and not any(entry["kind"] == "verdict" for entry in self.journal.entries):
            self.append("verdict", JUDGE, ending["stage_id"], json.dumps(self.court.s["verdict"], ensure_ascii=False),
                        meta={"outcome": copy.deepcopy(self.court.s["verdict"]), "judicial_disposition": copy.deepcopy(ending)})

    def sync(self, completed):
        super().sync(completed)
        court = self.court.s
        ending = court.get("termination")
        if ending:
            self.state.d["flags"]["termination_reason"] = "judgment_of_acquittal"
            self.state.d["flags"]["court_termination"] = copy.deepcopy(ending)
        if court["verdict"]:
            path = self.run / "jury_record.json"
            exported = json.loads(path.read_text(encoding="utf-8"))
            exported["judicial_dispositions"] = copy.deepcopy(court["count_dispositions"])
            exported["received_argument_history"] = copy.deepcopy(court["receipt_history"])
            if ending:
                exported.update(admitted_evidence=None, arguments=None, instructions=None,
                                source="court_disposition_with_prior_recipient_history")
            path.write_text(json.dumps(exported, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
