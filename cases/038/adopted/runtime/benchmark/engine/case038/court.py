"""Scope live proof and jury delivery to the specific accused and object."""

from copy import deepcopy

from ..case032.primitives import digest, identifiers
from ..case_service_v1.access import COURT, LAWYERS, require
from ..case_service_v1.court import DEF, PRO, Court as SharedCourt


REQUIRED = {"JI_OBJECT", "JI_CONTROL", "JI_EXCUSE", "JI_SEPARATE"}
CROWN_PROOF = {
    "C01": {"F02", "F03", "F04", "F09", "F12", "F13"},
    "C02": {"F02", "F05", "F07", "F08", "F12", "F16"},
}


class Court(SharedCourt):
    def allowed(self, role):
        actions = super().allowed(role)
        actions.difference_update({"request_discovery", "elect_testimony"})
        stage = self.stage["stage_id"]
        if self.s["verdict"] is None:
            if stage == "r1_opening" and role in self.jurors:
                actions.add("acknowledge_argument")
            if stage == "r4_recorded_defense" and role == DEF and stage not in self.s["closures"]:
                actions.add("present_source_excerpt")
        return actions

    def view(self, session):
        view = super().view(session)
        actor = self.access.actor(session)
        if actor in self.jurors:
            view["matter_labels"] = {"C01": "Accused A", "C02": "Accused B"}
        if actor not in COURT:
            return view
        for exam in view["examinations"].values():
            exam.pop("callback_input", None)
        for item in view["arguments"].values():
            item.pop("trap", None)
        for witness in view["witness_catalog"]:
            witness["source_fact_ids"] = self.access.known_fact_ids(witness["role_id"])
        view["source_catalog"] = {key: dict(document_ids=self.access.facts[key]["doc_ids"],
                                          source_sections=self.access.facts[key]["source_locators"])
                                  for key in view["source_uses"]}
        if self.stage["kind"] == "instructions":
            view["instruction_catalog"] = deepcopy(self.instructions)
        if actor in LAWYERS:
            view["public_action_contracts"] = {
                "write_artifact": "Use the filename as target and artifact text in reason with sources already read.",
                "examine": "Name a listed witness, current fact_ids, read documents and a question.",
                "offer_exhibit": "Use a same-stage exam_id, returned fact_ids, one authorized use and the represented charge_id.",
                "object": "Choose a current opposing target, a public charge and ground. Explain the particular source problem.",
                "request_instruction": "Use an identified direction, your charge and its read legal authorities.",
                "closing": "Use the charge you address and give the argument in reason with the actual document and law IDs.",
            }
            if actor == DEF and self.stage["stage_id"] == "r4_recorded_defense":
                view["public_action_contracts"]["present_source_excerpt"] = {
                    "target": "M07", "fact_ids": ["F18"], "documents": ["M07"], "law_ids": ["L_DEFENSE_COUNSEL"],
                    "reason": "Present the published attributed defense of Accused A for the recorded_defense use.",
                }
        return view

    def jury_arguments(self):
        admitted = {row["offer_id"] for row in self.jury_evidence()}
        visible_docs = {doc for key in admitted for doc in self.s["offers"][key]["documents"]}
        return [
            dict(argument_id=key, actor=row["actor"], kind=row["kind"], charge_id=row["charge_id"],
                 text=row["text"] if row["decision"] == "deliver" else None, correction=row["correction"],
                 documents=[doc for doc in row["documents"] if doc in visible_docs] if row["decision"] == "deliver" else [],
                 law_ids=row["law_ids"] if row["decision"] == "deliver" else [])
            for key, row in self.s["arguments"].items() if row["decision"] in {"deliver", "exclude"}
        ]

    def present_record(self, role, target, action):
        require(not self.pending(), "Resolve the current objection before presenting the record.")
        facts = action.get("fact_ids")
        require(target == "M07" and identifiers(facts) and facts == ["F18"], "Identify the exact published defense excerpt.")
        self.cite(role, action, ["M07"], ["L_DEFENSE_COUNSEL"])
        require("r3_exhibits" in self.s["closures"], "The Crown case must be closed first.")
        key = self.identifier("EX", "exams")
        self.s["exams"][key] = dict(exam_id=key, actor=role, witness="COURT_RECORD", phase="merits",
                                   stage="r4_recorded_defense", question=action["reason"],
                                   fact_ids=facts, documents=["M07"])
        return dict(exam_id=key, facts=[self.access.fact_view(facts[0])], attributed_source_only=True)

    def disclose(self):
        new = [key for key in self.stage["release_documents"] if key not in self.access.state["disclosed"]]
        if new:
            self.access.state["disclosed"].extend(new)
            info = dict(stage=self.stage["stage_id"], document_ids=new, roles=sorted(COURT),
                        reason="scheduled_stage_release", admission_effect="none")
            self.access.state["disclosure_events"].append(info)
            self.emit("source_disclosure", "SYSTEM", info, COURT)

    def _act(self, session, role, kind, target, action):
        stage = self.stage["stage_id"]
        if kind == "present_source_excerpt":
            return self.present_record(role, target, action)
        if role == DEF and "charge_id" in action:
            require(action["charge_id"] == "C01", "Defense counsel represents Accused A. Keep the other matter separate.")
        if kind == "close_evidence" and stage == "r3_exhibits":
            for count, required in CROWN_PROOF.items():
                decided = {fact for row in self.s["offers"].values()
                           if row["actor"] == PRO and row["decision"] and row["charge_id"] == count for fact in row["fact_ids"]}
                require(required <= decided, "Resolve the individualized Crown offers and object evidence before closure.")
        if kind in {"request_instruction", "object_instruction"}:
            proposal = next((row for row in self.instructions if row["id"] == target), None)
            require(proposal is not None and action.get("charge_id") in self.charges, "Cite a current direction and a represented charge.")
            self.cite(role, action, laws=proposal["legal_ids"])
        if kind == "rule_instruction" and action.get("decision") == "withdraw":
            request = self.s["instruction_requests"].get(target, {})
            require(request.get("instruction_id") not in REQUIRED, "Retain the operative directions on the object, control, excuse and separate findings.")
        if kind == "finalize_verdict":
            require(stage == "r5_disposition" and set(self.s["votes"]) == self.jurors,
                    "Finish five rounds and collect all twelve private ballots before disposition.")
            require(REQUIRED <= {row["id"] for row in self.s["instructions"]} and
                    self.s["instruction_revision"] == self.s["issued_revision"] and
                    set(self.s["closures"]) == set(self.rules["closure_stages"]), "Complete both evidence closures and operative directions.")
            require(all(row["input"]["instructions"] == self.s["instructions"] and row["input_sha256"] == digest(row["input"])
                        for row in self.s["votes"].values()), "Bind each ballot to its actual operative directions.")
        result = super()._act(session, role, kind, target, action)
        if kind in {"request_instruction", "object_instruction"}:
            self.s["instruction_requests"][result["request_id"]].update(documents=action.get("documents", []),
                                                                       law_ids=action.get("law_ids", []))
        if kind == "advance":
            self.disclose()
        return result
