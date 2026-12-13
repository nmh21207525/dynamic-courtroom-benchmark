"""Separate merits findings and the parent-gated prior in the shared court."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.access import require
from ..case_service_v1.court import COURT, DEF, JUDGE, LAWYERS, Court as SharedCourt, unanswered_sources


MAIN = "C01"
OTHER = "C02"
PRIOR = "A01"
MERITS = "r5_merits_ballots"
INQUIRY = "r5_deferred_record"
END = "r5_disposition"
PRIOR_DOC = "M14"
REQUIRED_DIRECTIONS = {"JI_ELEMENTS", "JI_COMPARISON", "JI_REPORT"}
PRIOR_DIRECTION = (
    "Determine the deferred allegation A01 separately from the completed merits. Consider a qualifying certificate "
    "and proof that the accused is the person it identifies. The reported summary and the identifying witness "
    "have distinct functions. The merits finding does not establish identity on this allegation."
)


class Court(SharedCourt):
    def __init__(self, case):
        super().__init__(case)
        self.s.update(merits_verdict=None, reported_defense=None, prior_arguments={}, prior_votes={}, prior_requests={},
                      prior_outcome=None, opened_prior=False)

    @property
    def prior_triggered(self):
        return self.s["merits_verdict"] is not None and self.s["merits_verdict"][MAIN] == "guilty"

    def allowed(self, role):
        actions = super().allowed(role)
        if self.s["verdict"] is not None:
            return actions
        stage = self.stage["stage_id"]
        actions.discard("elect_testimony")
        if stage == "r1_opening" and role in self.jurors:
            actions.add("acknowledge_argument")
        if stage == "r4_comparison" and role == JUDGE and self.s["reported_defense"] is None:
            actions.add("receive_report")
        if stage == MERITS:
            if role in self.jurors and role not in self.s["votes"]:
                actions.add("vote_counts")
            if role == JUDGE and self.s["merits_verdict"] is None:
                actions.add("finalize_merits")
        if stage == INQUIRY:
            if not self.prior_triggered or self.s["opened_prior"]:
                actions -= {"examine", "offer_exhibit", "ask_judge", "object", "rule_objection", "rule_evidence", "request_discovery"}
            if self.prior_triggered and not self.s["opened_prior"]:
                if role in LAWYERS:
                    actions.add("prior_argument")
                if role == JUDGE:
                    actions.update({"rule_evidence", "open_prior_ballots"})
            if self.s["opened_prior"]:
                if role in self.jurors and role not in self.s["prior_votes"]:
                    actions.add("vote_prior")
                if role == JUDGE and self.s["prior_outcome"] is None:
                    actions.add("finalize_prior")
        return actions

    def jury_arguments(self):
        return [dict(argument_id=key, actor=row["actor"], kind=row["kind"], charge_id=row["charge_id"],
                     text=row["text"] if row["decision"] == "deliver" else None, correction=row["correction"],
                     documents=row["documents"], law_ids=row["law_ids"])
                for key, row in self.s["arguments"].items() if row["decision"] in {"deliver", "exclude"}]

    def view(self, session):
        role = self.access.actor(session)
        record = super().view(session)
        if self.stage["stage_id"] == INQUIRY and not self.prior_triggered and role in COURT:
            record["witness_catalog"] = []
        if self.s["merits_verdict"] is not None and role in COURT:
            record["merits_findings"] = deepcopy(self.s["merits_verdict"])
        if self.s["reported_defense"] is not None and role in self.jurors:
            record["reported_defense"] = deepcopy(self.s["reported_defense"])
        if self.stage["stage_id"] == INQUIRY and self.prior_triggered:
            if role in COURT:
                record["deferred_issue"] = dict(id=PRIOR, parent=MAIN, statutory_direction=PRIOR_DIRECTION)
            if role in self.jurors:
                record["deferred_issue"] = self.prior_packet(session) if self.s["opened_prior"] else dict(id=PRIOR, state="taking_evidence")
        return record

    def prior_packet(self, session):
        role = self.access.actor(session)
        require(self.stage["stage_id"] == INQUIRY and self.s["opened_prior"] and self.prior_triggered and role in self.jurors,
                "The deferred ballot is unavailable to this phase or role.")
        admitted = []
        for ident, offer in self.s["offers"].items():
            if offer["stage"] == INQUIRY and offer["decision"] == "admitted":
                admitted.extend(dict(offer_id=ident, fact=self.access.fact_view(f), use=offer["use"])
                                for f in offer["fact_ids"])
        return dict(role=role, stage=INQUIRY, allegation_id=PRIOR, parent_charge=MAIN,
                    evidence=admitted, arguments=deepcopy(list(self.s["prior_arguments"].values())),
                    instruction=PRIOR_DIRECTION)

    def emit(self, kind, actor, data, audience=COURT):
        if kind == "vote_prior" or kind == "accepted_action" and data.get("action") == "vote_prior":
            audience = {actor}
        return super().emit(kind, actor, data, audience)

    def _act(self, session, role, kind, target, fields):
        stage = self.stage["stage_id"]
        if kind == "advance":
            if stage == "r4_comparison":
                require(self.s["reported_defense"] is not None, "Receive the attributed defense account in its limited form.")
            if stage == MERITS:
                require(self.s["merits_verdict"] is not None, "Record the two merits findings first.")
            if stage == INQUIRY and self.prior_triggered:
                require(self.s["prior_outcome"] is not None, "Resolve the triggered deferred allegation before advancing.")
            result = super()._act(session, role, kind, target, fields)
            releases = list(self.stage["release_documents"])
            if self.stage["stage_id"] == INQUIRY and self.prior_triggered:
                releases.append(PRIOR_DOC)
            if releases:
                self.access.state["disclosed"].extend(releases)
                disclosure = dict(stage=self.stage["stage_id"], document_ids=releases, roles=sorted(COURT),
                                  reason="authorized_stage_release", admission_effect="none")
                self.access.state["disclosure_events"].append(disclosure)
                self.emit("source_disclosure", JUDGE, disclosure)
            return result
        if kind == "receive_report":
            require(target == "M13", "Use the authorized reported defense account.")
            self.cite(role, fields, ["M13"])
            packet = dict(document_id="M13", status="reported_unsworn_account", excerpts=[self.access.fact_view("F43"), self.access.fact_view("F44")],
                          direction="These are words attributed to the accused in the report. Weigh the account and its limitations without treating it as sworn examination.")
            self.s["reported_defense"] = packet
            return deepcopy(packet)
        if kind == "finalize_merits":
            self.ready()
            require(self.s["merits_verdict"] is None and set(self.s["votes"]) == self.jurors,
                    "Require one private merits ballot from every configured juror.")
            require(REQUIRED_DIRECTIONS <= {d["id"] for d in self.s["instructions"]},
                    "Issue all operative merits directions.")
            self.s["merits_verdict"] = super()._act(session, role, "finalize_verdict", target, fields)
            self.s["verdict"] = None
            return deepcopy(self.s["merits_verdict"])
        if kind == "finalize_verdict":
            require(stage == END and self.s["merits_verdict"] is not None and
                    (not self.prior_triggered or self.s["prior_outcome"] is not None),
                    "Complete the merits and any triggered deferred decision first.")
            self.s["verdict"] = deepcopy(self.s["merits_verdict"])
            return deepcopy(self.s["verdict"])
        if kind == "offer_exhibit" and stage == INQUIRY:
            require(fields.get("charge_id") == MAIN and fields.get("use") == "prior_identity",
                    "Limit this submission to identification in the deferred allegation.")
        if kind == "prior_argument":
            require(target == PRIOR and fields.get("documents") == [PRIOR_DOC], "Cite the authorized deferred record for A01.")
            self.cite(role, fields, [PRIOR_DOC], ["L_CERT", "L_DEFER"])
            self.s["prior_arguments"][role] = dict(actor=role, text=fields["reason"], documents=[PRIOR_DOC],
                                                    law_ids=fields["law_ids"])
            return dict(allegation_id=PRIOR, state="submitted", effect="argument_only")
        if kind == "open_prior_ballots":
            self.ready()
            require(any(row["stage"] == INQUIRY and row["decision"] in {"admitted", "excluded"}
                        for row in self.s["offers"].values()) or "F48" in unanswered_sources(
                            self.s,actor="R_PROSECUTOR",charge=MAIN,stage=INQUIRY),
                    "Resolve the deferred source or record the scheduled unanswered examination.")
            self.s["opened_prior"] = True
            return dict(allegation_id=PRIOR, state="awaiting_private_ballots")
        if kind == "vote_prior":
            row = fields.get("votes")
            require(target == PRIOR and isinstance(row, dict) and set(row) == {PRIOR}, "Vote only on the deferred allegation.")
            ballot = row[PRIOR]
            require(isinstance(ballot, dict) and set(ballot) == {"decision", "reason"} and
                    ballot["decision"] in {"proved", "not_proved"} and isinstance(ballot["reason"], str) and ballot["reason"].strip(),
                    "Provide one reasoned deferred finding.")
            packet = self.prior_packet(session)
            checksum = digest(packet)
            require(fields.get("analysis", {}).get("input_sha256") == checksum, "Bind the actual private deferred input.")
            self.s["prior_votes"][role] = dict(input=packet, input_sha256=checksum, ballot=deepcopy(row))
            return dict(allegation_id=PRIOR, ballot_recorded=True, private=True)
        if kind == "finalize_prior":
            require(set(self.s["prior_votes"]) == self.jurors, "Require one private deferred ballot from every configured juror.")
            values = {row["ballot"][PRIOR]["decision"] for row in self.s["prior_votes"].values()}
            self.s["prior_outcome"] = next(iter(values)) if len(values) == 1 else "hung"
            return dict(allegation_id=PRIOR, decision=self.s["prior_outcome"], parent_charge=MAIN)
        if kind == "rule_instruction":
            request = self.s["instruction_requests"].get(target, {})
            require(fields.get("decision") != "withdraw" or request.get("instruction_id") not in REQUIRED_DIRECTIONS,
                    "Retain the mandatory elements and source-use directions.")
        return super()._act(session, role, kind, target, fields)
