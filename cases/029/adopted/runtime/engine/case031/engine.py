"""Project the case's courtroom actions through the pinned shared runner."""
from __future__ import annotations

import copy
import json

from ..case_service_v1.access import require
from ..case_service_v1.engine import SourceEngine
from .court import DEFENSE, JUDGE, IndictmentCourt

EVENT_NAMES = {
    "file_motion": "motion_filed",
    "offer_exhibit": "exhibit_offered",
    "offer_record": "exhibit_offered",
    "vote_counts": "jury_vote",
    "finalize_verdict": "verdict",
    "finalize_termination": "court_terminated",
}


class IndictmentEngine(SourceEngine):
    def __init__(self, world, state, journal, *, defense_backend=None, env_backend=None,
                 judge_backend=None, mock=False, seed=7, **kwargs):
        self.world, self.state, self.journal = world, state, journal
        self.run = journal.path.parent
        self.defense, self.env, self.judge = defense_backend, env_backend, judge_backend or env_backend
        self.mock, self.seed, self.profile, self.trial = mock, seed, None, None
        self.court = IndictmentCourt(world.case)
        saved = state.d.get("case_extension", {})
        if saved:
            require(saved["case_id"] == world.manifest["case_id"], "The saved run belongs to another case.")
            self.court.s = copy.deepcopy(saved["court_state"])
            self.court.rebind()
        self.cursor = saved.get("event_cursor", 0)
        require(type(self.cursor) is int and 0 <= self.cursor <= len(self.court.s["events"]),
                "The saved courtroom journal cursor is invalid.")
        self.model_requests = copy.deepcopy(saved.get("model_requests", []))
        self.juror_views = copy.deepcopy(saved.get("juror_views", {}))
        self.saved_policy = copy.deepcopy(saved.get("policy_state", {}))
        state.d["execution_protocol"] = world.execution_protocol
        state.d.setdefault("completed_stages", [])
        state.d["stage"] = (
            "done" if self.court.s["verdict"] or self.court.s["termination"] else self.court.sid
        )
        state.d["round"] = self.court.stage["round"]

    def configure_profile(self, profile):
        from .trial import IndictmentTrial
        require(profile in {None, "reference", "weak"}, "Unknown development profile.")
        self.profile = profile
        self.trial = IndictmentTrial(self)
        for key in ("documents", "laws", "history", "rejections"):
            if key in self.saved_policy:
                setattr(self.trial, key, copy.deepcopy(self.saved_policy[key]))
        if any(getattr(backend, "is_test_double", False) for backend in (self.defense, self.env, self.judge)):
            self.state.d["flags"]["injected_backend_fixture"] = True

    def _export_action(self, actor, stage, data, audience, source):
        action, target = data["action"], data.get("target")
        parameters = {k: v for k, v in data.items() if k != "votes"}
        refs = [*data.get("documents", []), *data.get("law_ids", [])]
        self.append("action", actor, stage, data.get("reason", ""), refs,
                    {"action": action, "parameters": parameters, "source_event": source}, audience)
        if action in {"read_document", "read_law"}:
            if action == "read_document":
                text = self.court.access.paths[target].read_text(encoding="utf-8")
                identifier = "doc_id"
            else:
                text, identifier = self.court.access.laws[target]["text"], "legal_id"
            self.append("tool_result", actor, stage, text, (target,),
                        {"tool": action, identifier: target, "source_event": source}, audience)
        if action == "write_artifact":
            path = self.run / "artifacts" / target
            path.parent.mkdir(exist_ok=True)
            path.write_text(data["reason"], encoding="utf-8")
            self.append("artifact", actor, stage, data["reason"], refs,
                        {"filename": target, "source_event": source}, audience)

    def _export_examination(self, actor, stage, data, audience, source):
        exam = self.court.s["exams"][data["exam_id"]]
        self.append("question", actor, stage, exam["question"], exam["documents"],
                    {"witness": exam["witness"], "exam_id": exam["exam_id"], "source_event": source}, audience)
        self.append("testimony", exam["witness"], stage, "\n".join(f["text"] for f in data["facts"]),
                    [f["fact_id"] for f in data["facts"]],
                    {"exam_id": exam["exam_id"], "callback_input": exam["callback_input"],
                     "source_event": source}, audience)

    def export(self):
        for event in self.court.s["events"][self.cursor:]:
            kind, actor, stage, data, audience, source = (
                event[k] for k in ("kind", "actor", "stage", "data", "audience", "event_id")
            )
            if kind == "accepted_action":
                self._export_action(actor, stage, data, audience, source)
            elif kind == "examine":
                self._export_examination(actor, stage, data, audience, source)
            elif kind == "stage_entered":
                self.append(kind, actor, data["stage_id"],
                            meta={"source_event": source, "result": data}, audience=audience)
            else:
                self.append(EVENT_NAMES.get(kind, kind), actor, stage, json.dumps(data, ensure_ascii=False),
                            meta={"source_kind": kind, "result": data, "source_event": source}, audience=audience)
                if kind == "finalize_termination" and self.court.s["verdict"]:
                    self.append("verdict", JUDGE, stage, json.dumps(self.court.s["verdict"], ensure_ascii=False),
                                meta={"result": self.court.s["verdict"], "source_event": source,
                                      "judicial_disposition": data}, audience=audience)
        self.cursor = len(self.court.s["events"])

    def sync(self, completed):
        from ..llm import atomic
        super().sync(completed)
        state, court = self.state.d, self.court.s
        state["law_reads"] = list(court["access"]["law_read"][DEFENSE])
        if court["verdict"]:
            # The report uses the shared count map. The scorer accepts an
            # explicit charge list, which retains non-C charge identifiers.
            state["verdict"] = {
                "charges": [
                    {"charge_id": count, "decision": decision}
                    for count, decision in court["verdict"].items()
                ],
            }
        terminal = court["termination"]
        if terminal:
            state["stage"] = "done"
            state["flags"]["termination_reason"] = (
                "judgment_of_acquittal" if court["verdict"] else "mistrial_without_merits"
            )
            state["flags"]["court_termination"] = copy.deepcopy(terminal)
        if court["verdict"] or terminal:
            output = self.run / "jury_record.json"
            row = json.loads(output.read_text(encoding="utf-8")) if output.exists() else {}
            if terminal:
                row.update(protocol="jury-record-1.0", source="current_court_order_and_actual_recipient_history",
                           juror_inputs=[], admitted_evidence=None, arguments=None, instructions=None)
            row.update(judicial_dispositions=court["court_orders"],
                       received_argument_history=court["receipt_history"],
                       received_directions=court["instruction_receipts"],
                       received_corrections=court["correction_receipts"],
                       remedy_receipts=court["remedy_receipts"])
            atomic(output, row)
