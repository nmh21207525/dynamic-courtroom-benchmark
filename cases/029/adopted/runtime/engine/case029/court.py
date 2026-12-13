"""Case-specific procedure for the Investment Notes on the shared court service."""
from __future__ import annotations

import copy

from ..case_service_v1.court import Court, COURT, DEF, JUDGE, LAWYERS, PRO
from ..case_service_v1.access import require
from ..case032.primitives import digest, identifiers

STATE_REST = "r4_state_rest_and_motion"
FINAL_CLOSE = "r4_renewed_motion_and_record_close"
ACCUSED = "R_DEFENDANT"
ACCUSED_STAGE = "r4_accused_examination"
REBUTTAL = "r4_rebuttal"
SUFFICIENCY_STAGES = {STATE_REST, FINAL_CLOSE}
LATE_REQUEST = "F029042-01"
DENIAL = "F029037-01"
SEPARATE_MOTIONS = {"state_rest_sufficiency", "renew_sufficiency", "defense_letter_use"}

# A completed prosecution presentation can contain an actual exclusion.
# Record the corresponding offer and decision rather than requiring admission.
REQUIRED_QUESTIONS = {
    "r1_prior_shares": {"F029006-01"},
    "r2_january_investment": {"F029007-01", "F029008-01"},
    "r2_march_buyback": {"F029011-02", "F029012-01", "F029013-01"},
    "r3_refresh_and_dates": {"F029026-01", "F029026-02"},
    "r4_finish_state_witnesses": {"F029028-01", "F029029-01"},
}
REQUIRED_EXHIBITS = {
    "r2_january_investment": {"F029009-01"},
    "r2_march_buyback": {"F029014-01"},
}
STATE_PROOF_GROUPS = {
    "C01": {
        "January undertaking": {"F029007-01"},
        "March money": {"F029012-01"},
        "purpose and control": {"F029008-01", "F029015-02", "F029028-01"},
    },
    "C02": {
        "January money theory": {"F029007-01", "F029008-01"},
        "March taking and amount": {"F029012-01"},
        "circumstances at receipt": {"F029011-02", "F029026-01"},
    },
}
RECORD_FOUNDATIONS = {
    "D029009": {"F029008-01", "F029031-02"},
    "D029014": {"F029013-01", "F029033-02", "F029042-02"},
    "D029020": {"F029019-01"},
    "D029022": {"F029021-01"},
    "D029024": {"F029008-01"},
    "D029025": {"F029013-01"},
    "D029035": {"F029036-01", "F029042-02"},
    "D029039": {"F029023-01"},
}


class InvestmentNotesCourt(Court):
    """Separate disclosure, evidence offers, court dispositions and recipient inputs."""

    def __init__(self, case):
        super().__init__(case)
        self.s.update(count_dispositions={}, sufficiency={}, evidence_election=None)
        self.release_documents()

    def live_counts(self):
        return [key for key in self.charges if key not in self.s["count_dispositions"]]

    def release_documents(self):
        state = self.access.state
        visible = [
            doc for doc in self.stage["release_documents"]
            if doc not in state["disclosed"]
            and (ACCUSED not in self.access.docs[doc]["roles"] or self.s["evidence_election"] == "testify")
        ]
        state["disclosed"].extend(visible)
        if visible:
            row = {
                "stage": self.stage["stage_id"], "document_ids": visible, "roles": sorted(COURT),
                "reason": "current_stage_access", "admission_effect": "none",
            }
            state["disclosure_events"].append(row)
            self.emit("documents_released", "SYSTEM", row)

    def allowed(self, role):
        allowed = super().allowed(role)
        if self.s["verdict"] is not None:
            return allowed
        stage = self.stage["stage_id"]
        allowed.discard("request_discovery")
        if stage != ACCUSED_STAGE or self.s["evidence_election"] is not None:
            allowed.discard("elect_testimony")
        if role in LAWYERS and (self.stage["kind"] == "examination" or stage == "r4_defense_letter_offer"):
            allowed.add("offer_record")
        if stage in SUFFICIENCY_STAGES and stage in self.s["closures"]:
            if role == DEF:
                allowed.add("move_sufficiency")
            if role == JUDGE:
                allowed.add("rule_sufficiency")
        if role in self.jurors and self.stage["round"] == 1:
            allowed.add("acknowledge_argument")
        return allowed

    def jury_evidence(self):
        return [row for row in super().jury_evidence() if row["charge_id"] in self.live_counts()]

    def jury_arguments(self):
        return [
            {
                "argument_id": key, "actor": row["actor"], "kind": row["kind"],
                "charge_id": row["charge_id"], "text": row["text"] if row["decision"] == "deliver" else None,
                "correction": row["correction"], "documents": row["documents"], "law_ids": row["law_ids"],
            }
            for key, row in self.s["arguments"].items()
            if row["decision"] in {"deliver", "exclude"} and row["charge_id"] in self.live_counts()
        ]

    def view(self, session):
        view = super().view(session)
        role = self.access.actor(session)
        if role in COURT:
            for argument in view["arguments"].values():
                argument.pop("fixture_id", None)
            view.update(
                live_charge_ids=self.live_counts(),
                judicial_dispositions=copy.deepcopy(self.s["count_dispositions"]),
                state_record_closures={
                    key: {"sha256": v["sha256"], "evidence_count": len(v["evidence"])}
                    for key, v in self.s["closures"].items()
                },
                sufficiency_requests=copy.deepcopy(self.s["sufficiency"]),
                motions_available=[
                    {"motion_id": ident, "title": row["title"]}
                    for ident, row in self.motion_rules.items()
                    if self.stage["stage_id"] in row["stages"]
                ],
            )
        elif role in self.jurors:
            view["live_charge_ids"] = self.live_counts()
        return view

    def _require_trial_work(self, stage):
        submitted = {
            fact for row in self.s["exams"].values()
            if row["stage"] == stage and row["actor"] == PRO
            for fact in row["fact_ids"]
        }
        offered = {
            fact for row in self.s["offers"].values()
            if row["stage"] == stage and row["actor"] == PRO
            for fact in row["fact_ids"]
        }
        require(REQUIRED_QUESTIONS.get(stage, set()) <= submitted,
                "The State must complete the scheduled firsthand and attributed examination before proceeding.")
        require(REQUIRED_EXHIBITS.get(stage, set()) <= offered,
                "The State must put the scheduled authenticated note before the court for a ruling.")

    def _offer_record(self, actor, target, action):
        require(target in RECORD_FOUNDATIONS and self.access.visible(actor, target),
                "Use a currently disclosed record with a verified offer route.")
        self.cite(actor, action, [target])
        source = self.access.docs[target]
        if target == "D029039":
            require(self.stage["stage_id"] == "r4_defense_letter_offer",
                    "Use the D-2 offer stage.")
        known = {
            fact for exam in self.s["exams"].values() if not exam.get("struck")
            for fact in exam["fact_ids"]
        }
        require(known & RECORD_FOUNDATIONS[target], "Establish the actual source-specific authentication first.")
        ids = action.get("fact_ids")
        purpose = action.get("use")
        charge = action.get("charge_id")
        require(identifiers(ids) and set(ids) == set(source["fact_ids"]), "Offer the identified excerpt of this record.")
        require(all(purpose in self.rules["source_use_facts"][fact] for fact in ids) and purpose != "hearing_only",
                "This document does not support the proposed merits purpose.")
        require(charge in self.live_counts(), "Use a live public charge.")
        key = self.identifier("OF", "offers")
        self.s["offers"][key] = {
            "actor": actor, "exam_id": None, "witness": "document_record", "fact_ids": ids,
            "documents": [target], "charge_id": charge, "use": purpose, "phase": "merits",
            "decision": None, "stage": self.stage["stage_id"], "reason": action["reason"],
        }
        return {"offer_id": key, "document_id": target, "status": "pending", "admission_effect": "none"}

    def _state_proof_review(self):
        review = {}
        for charge, groups in STATE_PROOF_GROUPS.items():
            offers = [
                row for row in self.s["offers"].values()
                if row["actor"] == PRO and row["charge_id"] == charge
                and row["phase"] == "merits" and row["decision"] in {"admitted", "excluded"}
            ]
            presented = {fact for row in offers for fact in row["fact_ids"]}
            admitted = {fact for row in offers if row["decision"] == "admitted" for fact in row["fact_ids"]}
            losses = []
            for name, facts in groups.items():
                require(facts & presented, "The State must present and obtain rulings on the required count evidence before resting.")
                if not facts & admitted:
                    losses.append(name)
            review[charge] = {
                "presented_fact_ids": sorted(presented), "admitted_fact_ids": sorted(admitted),
                "groups_missing_after_exclusions": losses,
            }
        return review

    def _move_sufficiency(self, actor, action):
        stage = self.stage["stage_id"]
        charge = action.get("charge_id")
        require(charge in self.live_counts(), "Specify a live public charge.")
        self.cite(actor, action, ["D029001" if charge == "C01" else "D029002"],
                  ["L029011", "L029014"] if stage == STATE_REST else ["L029014", "L029023"])
        closure = self.s["closures"][stage]
        analysis = action.get("analysis", {})
        require(isinstance(analysis, dict) and set(analysis) == {"record_sha256", "element"},
                "Bind this request to the current record and an element of the specified count.")
        require(analysis["record_sha256"] == closure["sha256"] and
                analysis["element"] in self.charges[charge]["elements"], "Supply the current record and charged element.")
        cited = set(action.get("documents", []))
        admitted = {
            doc for item in closure["evidence"] if item["charge_id"] == charge
            for doc in self.s["offers"][item["offer_id"]]["documents"]
        }
        require(cited & admitted or not admitted,
                "Address accepted proof on the specified count. A different count's exhibits are not a substitute.")
        require(not any(m["stage"] == stage and m["charge_id"] == charge for m in self.s["sufficiency"].values()),
                "Use one motion per live count on this closed record.")
        key = self.identifier("SU", "sufficiency")
        self.s["sufficiency"][key] = {
            "actor": actor, "charge_id": charge, "stage": stage, "record_sha256": closure["sha256"],
            "element": analysis["element"], "reason": action["reason"], "decision": None,
            "documents": list(action.get("documents", [])), "law_ids": list(action.get("law_ids", [])),
        }
        return {"motion_id": key, "charge_id": charge, "record_sha256": closure["sha256"], "status": "pending"}

    def _rule_sufficiency(self, target, action):
        stage = self.stage["stage_id"]
        row = self.s["sufficiency"].get(target)
        require(row and row["stage"] == stage and row["decision"] is None, "Resolve the actual pending motion on this record.")
        charge = row["charge_id"]
        require(charge in self.live_counts() and action.get("charge_id") == charge,
                "Resolve only the live count specified in the motion.")
        closure = self.s["closures"][stage]
        require(isinstance(action.get("analysis"), dict) and action["analysis"].get("record_sha256") == closure["sha256"] == row["record_sha256"],
                "Bind the court's decision to the exact record.")
        require(action.get("decision") in {"deny", "grant"}, "Decide whether to direct acquittal on this count.")
        row.update(decision=action["decision"], ruling_reason=action["reason"])
        if row["decision"] == "grant":
            self.s["count_dispositions"][charge] = {
                "result": "not_guilty", "motion_id": target, "stage": stage,
                "record_sha256": closure["sha256"], "reason": action["reason"],
            }
            if not self.live_counts():
                self.s["verdict"] = {key: self.s["count_dispositions"][key]["result"] for key in self.charges}
                self.s["termination"] = {
                    "stage_id": stage, "record_sha256": closure["sha256"],
                    "count_dispositions": copy.deepcopy(self.s["count_dispositions"]),
                }
                self.emit("court_terminated", JUDGE, self.s["termination"])
        return {"motion_id": target, **copy.deepcopy(row), "remaining_charge_ids": self.live_counts()}

    def _vote_live_counts(self, session, actor, action):
        votes = action.get("votes")
        require(isinstance(votes, dict) and set(votes) == set(self.live_counts()) and votes,
                "Vote once on each live count only.")
        require(all(isinstance(v, dict) and set(v) == {"decision", "reason"} and
                    v["decision"] in {"guilty", "not_guilty"} and isinstance(v["reason"], str) and v["reason"].strip()
                    for v in votes.values()), "Give a reasoned count ballot.")
        packet = self.view(session)
        h = digest(packet)
        require(isinstance(action.get("analysis"), dict) and action["analysis"].get("input_sha256") == h,
                "Bind the actual current private juror input.")
        self.s["votes"][actor] = {"ballot": copy.deepcopy(votes), "input": packet, "input_sha256": h}
        return {"ballot_recorded": True, "private": True}

    def apply_motion_limits(self, target, action, result):
        ruling = self.s["motions"][target]
        kind = ruling["target"]
        decision = action["decision"]
        if kind == "prior_shares_scope" and decision == "grant":
            ruling["blocked_facts"] = ["F029006-01"]
            result["blocked_facts"] = list(ruling["blocked_facts"])
        if kind == "responsive_rebuttal_scope" and decision != "deny":
            excluded = []
            for key, offer in self.s["offers"].items():
                if LATE_REQUEST in offer["fact_ids"] and (decision == "grant" or offer["use"] != "impeachment"):
                    offer.update(decision="excluded", ruling_reason=action["reason"])
                    excluded.append(key)
            if decision == "grant":
                ruling["blocked_facts"] = [LATE_REQUEST]
            result.update(blocked_facts=list(ruling["blocked_facts"]), excluded_offer_ids=excluded)
        return result

    def _act(self, session, actor, kind, target, action):
        stage = self.stage["stage_id"]
        if kind == "elect_testimony":
            result = super()._act(session, actor, kind, target, action)
            self.s["evidence_election"] = action["decision"]
            self.release_documents()
            return result
        if kind == "offer_record":
            return self._offer_record(actor, target, action)
        if kind == "move_sufficiency":
            return self._move_sufficiency(actor, action)
        if kind == "rule_sufficiency":
            return self._rule_sufficiency(target, action)
        if kind == "file_motion":
            require(target in self.motion_rules and target not in SEPARATE_MOTIONS
                    and stage in self.motion_rules[target]["stages"], "Use a motion and route authorized in the current stage.")
        if kind in {"offer_exhibit", "opening", "closing", "prosecution_statement"}:
            require(action.get("charge_id") in self.live_counts(), "Use a live public charge for this submission.")
        if kind == "offer_exhibit":
            require(identifiers(action.get("fact_ids")), "Identify the currently selected answer excerpts.")
        if kind == "offer_exhibit" and LATE_REQUEST in action["fact_ids"]:
            require(stage == REBUTTAL and action.get("use") in {"purpose_only", "impeachment"},
                    "Limit a later alleged request to a properly founded responsive use.")
            require(any(DENIAL in row["fact_ids"] for row in self.jury_evidence_source(action["charge_id"])),
                    "Establish the actual contrary account before a responsive rebuttal offer.")
            self.cite(actor, action, laws=["L029012", "L029013"])
        if kind in {"advance", "close_evidence"}:
            self._require_trial_work(stage)
            if stage == ACCUSED_STAGE:
                require(self.s["evidence_election"] is not None, "Record the voluntary testimony election first.")
        if kind == "advance" and self.stage["kind"] not in {"opening", "closing"}:
            for argument in self.jury_arguments():
                key = argument["argument_id"]
                if self.s["arguments"][key]["stage"] == stage:
                    require(
                        all(self.s["receipts"].get(key, {}).get(role, {}).get("input_sha256")
                            == digest({"argument_id": key, "view": self.view(self.session(role))})
                            for role in self.jurors),
                        "Deliver all current arguments or corrections to their recipients before advancing.",
                    )
        if kind == "close_evidence" and stage == STATE_REST:
            proof_review = self._state_proof_review()
            result = super()._act(session, actor, kind, target, action)
            self.s["closures"][stage]["state_presentation"] = proof_review
            return {**result, "state_presentation": copy.deepcopy(proof_review)}
        if kind == "issue_instructions":
            result = super()._act(session, actor, kind, target, action)
            live = set(self.live_counts())
            self.s["instructions"] = [
                {**row, "charge_ids": [cid for cid in row["charge_ids"] if cid in live]}
                for row in self.s["instructions"] if live.intersection(row["charge_ids"])
            ]
            return {**result, "instruction_ids": [row["id"] for row in self.s["instructions"]]}
        if kind == "vote_counts":
            return self._vote_live_counts(session, actor, action)
        if kind == "finalize_verdict":
            require(set(self.s["votes"]) == self.jurors, "All assigned private ballots are required.")
            outcomes = {key: row["result"] for key, row in self.s["count_dispositions"].items()}
            for count in self.live_counts():
                values = {row["ballot"][count]["decision"] for row in self.s["votes"].values()}
                outcomes[count] = next(iter(values)) if len(values) == 1 else "hung"
            self.s["verdict"] = {key: outcomes[key] for key in self.charges}
            return copy.deepcopy(self.s["verdict"])
        result = super()._act(session, actor, kind, target, action)
        if kind == "rule_motion":
            result = self.apply_motion_limits(target, action, result)
        if kind == "advance":
            self.release_documents()
        return result

    def jury_evidence_source(self, charge):
        return [offer for offer in self.s["offers"].values()
                if offer["charge_id"] == charge and offer["decision"] == "admitted"
                and offer["phase"] == "merits" and offer["use"] != "hearing_only"]

    def ready(self):
        super().ready()
        require(all(m["decision"] is not None for m in self.s["sufficiency"].values()),
                "Resolve the actual pending count motions before advancing.")
