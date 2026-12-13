"""Scope the libel trial's evidence and final conditional hearing."""

from copy import deepcopy

from ..case_service_v1.access import COURT, LAWYERS, require
from ..case_service_v1.court import DEF, JUDGE, PRO, Court as SharedCourt
from ..case032.primitives import identifiers


class Court(SharedCourt):
    record_stages = {"r2_publication", "r3_documents", "r4_reply"}

    def __init__(self, case):
        super().__init__(case)
        self.s.update(mitigation_eligible=False, mitigation_submission=None, mitigation_ruling=None)

    def allowed(self, role):
        actions = super().allowed(role)
        actions.discard("request_discovery")
        actions.discard("elect_testimony")
        stage = self.stage["stage_id"]
        if not self.stage["witnesses"]:
            actions.discard("examine")
        if role in LAWYERS and stage in self.record_stages and stage not in self.s["closures"]:
            actions.add("present_source_excerpt")
        if stage == "r5_disposition" and self.s["mitigation_eligible"] and self.s["verdict"] is None:
            if role == DEF and self.s["mitigation_ruling"] is None:
                actions.add("submit_mitigation")
            if role == JUDGE and self.s["mitigation_ruling"] is None:
                actions.add("rule_mitigation")
        return actions

    def view(self, session):
        view = super().view(session)
        role = self.access.actor(session)
        if role in COURT:
            for exam in view["examinations"].values():
                exam.pop("callback_input", None)
            for argument in view["arguments"].values():
                argument.pop("trap", None)
            if self.stage["stage_id"] == "r1_process":
                view["motion_catalog"] = [
                    {key: deepcopy(item[key]) for key in ("motion_id", "title", "requires_read", "legal_ids", "effect")}
                    for item in self.motion_rules.values()
                ]
            if self.stage["stage_id"] == "r5_instructions":
                view["instruction_catalog"] = [
                    {key: deepcopy(item[key]) for key in ("id", "legal_ids", "charge_ids")}
                    for item in self.instructions
                ]
            if self.stage["stage_id"] == "r2_publication" and self.access.visible(role, "M03"):
                view["witness_topics"] = {
                    "F08": "Delivery and the occasion",
                    "F09": "Recognition and words at delivery",
                    "F10": "Subsequent custody of the paper",
                    "F11": "Prior interactions on political subjects",
                }
            view["source_catalog"] = {key: dict(
                document_ids=self.access.facts[key]["doc_ids"],
                source_sections=self.access.facts[key]["source_locators"],
            ) for key in view["source_uses"]}
            if self.s["mitigation_eligible"]:
                view["conditional_disposition"] = {
                    "scope": "The count ballots support a guilty result. The court can receive a separate submission on mitigation.",
                    "submission": deepcopy(self.s["mitigation_submission"]),
                    "ruling": deepcopy(self.s["mitigation_ruling"]),
                }
            if role in LAWYERS:
                view["public_action_contracts"] = {
                    "present_source_excerpt": "Select actual source facts on a read document. This is a record presentation.",
                    "examine": "Question the named witness in the active hearing. Use the evidence IDs authorized for that witness.",
                    "offer_exhibit": "Use your actual same-stage presentation or examination ID, C01, and a permitted purpose.",
                    "object": "Give an opposing current submission ID, a public ground, C01, and the specific basis.",
                    "request_instruction": "Use a currently listed instruction ID, relevant law, and a concrete request.",
                }
        return view

    def jury_arguments(self):
        arguments = super().jury_arguments()
        admitted = {offer["offer_id"] for offer in self.jury_evidence()}
        public_documents = {document
                            for key, offer in self.s["offers"].items() if key in admitted
                            for document in offer["documents"]}
        for argument in arguments:
            argument["documents"] = [key for key in argument["documents"] if key in public_documents]
        return arguments

    def disclose(self, document_ids, reason):
        fresh = [key for key in document_ids if key not in self.access.state["disclosed"]]
        if not fresh:
            return
        self.access.state["disclosed"].extend(fresh)
        event = {
            "stage": self.stage["stage_id"], "document_ids": fresh, "roles": sorted(COURT),
            "reason": reason, "admission_effect": "none",
        }
        self.access.state["disclosure_events"].append(event)
        self.emit("source_disclosure", "SYSTEM", event, COURT)

    def _act(self, session, role, kind, target, action):
        if kind == "present_source_excerpt":
            return self.present(role, target, action)
        if kind == "submit_mitigation":
            self.cite(role, action, ["M11"], ["L_ACT_1798"])
            require(self.s["mitigation_submission"] is None, "Submit a single source-linked mitigation position.")
            require(action.get("charge_id") == "C01", "Use the live count identifier.")
            self.s["mitigation_submission"] = {
                "text": action["reason"], "documents": action["documents"], "law_ids": action["law_ids"],
            }
            return {"received_by": JUDGE, "scope": "mitigation", "charge_id": "C01"}
        if kind == "rule_mitigation":
            self.s["mitigation_ruling"] = {
                "reason": action["reason"], "submission": deepcopy(self.s["mitigation_submission"]),
                "scope": "mitigation", "verdict_effect": "none",
            }
            return self.s["mitigation_ruling"]
        if kind == "close_evidence":
            proven_route = {
                fact for offer in self.s["offers"].values()
                if offer["actor"] == PRO and offer["phase"] == "merits" and offer["decision"] is not None
                for fact in offer["fact_ids"]
            }
            require({"F03", "F04", "F05", "F08", "F09"} <= proven_route,
                    "Decide the actual publication evidence before closing the merits record.")
        if kind == "finalize_verdict":
            require(set(self.s["votes"]) == self.jurors, "A ballot from every scheduled juror is required.")
            require(not self.s["mitigation_eligible"] or self.s["mitigation_ruling"] is not None,
                    "Resolve the separate mitigation hearing on the actual ballot result first.")
        result = super()._act(session, role, kind, target, action)
        if kind == "advance":
            self.disclose(self.stage["release_documents"], "scheduled_stage_release")
        if kind == "vote_counts" and set(self.s["votes"]) == self.jurors:
            guilty = all(row["ballot"]["C01"]["decision"] == "guilty" for row in self.s["votes"].values())
            if guilty:
                self.s["mitigation_eligible"] = True
        return result

    def present(self, role, document, action):
        require(not self.pending(), "Resolve pending objections before presenting another source.")
        require(document in self.access.docs and self.access.visible(role, document),
                "Present only a currently accessible document.")
        self.cite(role, action, [document])
        facts = action.get("fact_ids")
        require(identifiers(facts) and facts and set(facts) <= set(self.access.docs[document]["fact_ids"]),
                "Select current facts bound to the cited document.")
        require(document not in {"M03", "M10", "M11"}, "Use the witness or the applicable hearing procedure.")
        require(all(self.rules["source_use_facts"][fact] != ["hearing_only"] for fact in facts),
                "A charging allegation or procedure note supplies no merits proof.")
        key = self.identifier("EX", "exams")
        self.s["exams"][key] = {
            "exam_id": key, "actor": role, "witness": "FILED_SOURCE", "question": action["reason"],
            "documents": [document], "fact_ids": list(facts), "phase": "merits",
            "stage": self.stage["stage_id"], "callback_input": None,
        }
        return {
            "exam_id": key, "facts": [self.access.fact_view(fact) for fact in facts],
            "source_form": "reviewed_document_excerpt",
        }
