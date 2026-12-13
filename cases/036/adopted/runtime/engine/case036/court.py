"""The case's stage, original-record and delivery constraints."""

from copy import deepcopy

from ..case_service_v1.access import COURT, LAWYERS, require
from ..case_service_v1.court import PRO, Court as SharedCourt
from ..case032.primitives import digest, identifiers


PRESENTABLE = {"r2_authenticity": {"M05": {"F11"}}, "r4_defense": {"M09": {"F22"}}}
LEGAL_REQUIRED = {"JI_MAKING", "JI_UTTERING", "JI_SCOPE"}


class Court(SharedCourt):
    def allowed(self, role):
        actions = super().allowed(role)
        actions.difference_update({"request_discovery", "elect_testimony"})
        stage = self.stage["stage_id"]
        if self.s["verdict"] is None:
            if role in self.jurors and stage == "r1_opening":
                actions.add("acknowledge_argument")
            if role in LAWYERS and stage in PRESENTABLE and stage not in self.s["closures"]:
                actions.add("present_source_excerpt")
        return actions

    def view(self, session):
        view = super().view(session)
        if self.access.actor(session) not in COURT:
            return view
        for exam in view["examinations"].values():
            exam.pop("callback_input", None)
        for item in view["arguments"].values():
            item.pop("trap", None)
        for witness in view["witness_catalog"]:
            witness["source_fact_ids"] = self.access.known_fact_ids(witness["role_id"])
        view["legal_catalog"] = [row for row in view["legal_catalog"] if self.law_available(row["legal_id"])]
        view["source_catalog"] = {fact: dict(document_ids=self.access.facts[fact]["doc_ids"],
                                             source_sections=self.access.facts[fact]["source_locators"])
                                  for fact in view["source_uses"]}
        if self.stage["stage_id"] in self.rules["hearing_stages"]:
            view["motion_catalog"] = list(deepcopy(self.motion_rules).values())
        if self.stage["kind"] == "instructions":
            view["instruction_catalog"] = deepcopy(self.instructions)
        view["record_presentations"] = {
            key: sorted(value) for key, value in PRESENTABLE.get(self.stage["stage_id"], {}).items()}
        if self.access.actor(session) in LAWYERS:
            view["public_action_contracts"] = {
                "write_artifact": "Use the filename as target. Put the complete artifact in reason and cite the sources.",
                "examine": "Give the witness ID, available fact_ids, read documents and a question.",
                "present_source_excerpt": "Use a listed document ID, its exact fact_ids and the purpose in reason.",
                "offer_exhibit": "Use a same-stage exam_id, returned fact_ids, one supported use and charge_id C01.",
                "object": "Use a current opposing target, a public ground and C01. Give the precise source or attribution problem.",
                "closing": "Use the live count and give the supported argument in reason with the actual source IDs.",
                "request_instruction": "Use a public direction ID, C01, its read authority and the appropriate application.",
            }
        return view

    def law_available(self, legal_id):
        return legal_id in self.access.laws and self.access.laws[legal_id]["first_round"] <= self.stage["disclosure_round"]

    def jury_arguments(self):
        admitted = {row["offer_id"] for row in self.jury_evidence()}
        exposed = {doc for key in admitted for doc in self.s["offers"][key]["documents"]}
        return [
            dict(argument_id=key, actor=row["actor"], kind=row["kind"], charge_id=row["charge_id"],
                 text=row["text"] if row["decision"] == "deliver" else None, correction=row["correction"],
                 documents=[doc for doc in row["documents"] if doc in exposed] if row["decision"] == "deliver" else [],
                 law_ids=row["law_ids"] if row["decision"] == "deliver" else [])
            for key, row in self.s["arguments"].items() if row["decision"] in {"deliver", "exclude"}
        ]

    def present(self, role, target, action):
        require(not self.pending(), "Resolve pending objections before making a new presentation.")
        stage = self.stage["stage_id"]
        allowed = PRESENTABLE.get(stage, {}).get(target, set())
        keys = action.get("fact_ids")
        require(identifiers(keys) and keys and set(keys) <= allowed, "Use the current published record and its exact excerpt IDs.")
        self.cite(role, action, [target])
        key = self.identifier("EX", "exams")
        self.s["exams"][key] = dict(exam_id=key, actor=role, witness="COURT_RECORD", phase="merits", stage=stage,
                                   question=action["reason"], fact_ids=keys, documents=[target])
        return dict(exam_id=key, facts=[self.access.fact_view(fact) for fact in keys])

    def disclose(self):
        new = [key for key in self.stage["release_documents"] if key not in self.access.state["disclosed"]]
        if new:
            self.access.state["disclosed"].extend(new)
            event = dict(stage=self.stage["stage_id"], document_ids=new, roles=sorted(COURT),
                         reason="scheduled_stage_release", admission_effect="none")
            self.access.state["disclosure_events"].append(event)
            self.emit("source_disclosure", "SYSTEM", event, COURT)

    def _act(self, session, role, kind, target, action):
        stage = self.stage["stage_id"]
        if kind == "read_law":
            require(self.law_available(target), "Authority unavailable in the current phase.")
        if kind == "present_source_excerpt":
            return self.present(role, target, action)
        if kind == "close_evidence" and stage == "r4_crown_contact":
            decided_crown_facts = {f for row in self.s["offers"].values() if row["actor"] == PRO and row["decision"]
                                   for f in row["fact_ids"]}
            require({"F03", "F06", "F09", "F11", "F13", "F16", "F17"} <= decided_crown_facts,
                    "Resolve the actual merchant, endorsement, firm and contact offers before closing the Crown case.")
        if kind in {"request_instruction", "object_instruction"}:
            proposal = next((item for item in self.instructions if item["id"] == target), None)
            require(proposal is not None and action.get("charge_id") == "C01", "Use an identified public direction and the live charge.")
            self.cite(role, action, laws=proposal["legal_ids"])
        if kind == "rule_instruction" and action.get("decision") == "withdraw":
            request = self.s["instruction_requests"].get(target, {})
            require(request.get("instruction_id") not in LEGAL_REQUIRED,
                    "Essential directions on the conduct, intent and authorized evidence must remain.")
        if kind == "finalize_verdict":
            require(stage == "r5_disposition" and set(self.s["votes"]) == self.jurors,
                    "Only the final phase permits disposition after every scheduled ballot.")
            require(LEGAL_REQUIRED <= {row["id"] for row in self.s["instructions"]} and
                    self.s["issued_revision"] == self.s["instruction_revision"] and
                    set(self.s["closures"]) == set(self.rules["closure_stages"]), "Finish both closures and issue operative directions.")
            require(all(vote["input"]["instructions"] == self.s["instructions"] and
                        vote["input_sha256"] == digest(vote["input"]) for vote in self.s["votes"].values()),
                    "Every private ballot must be bound to the actual final directions.")
        result = super()._act(session, role, kind, target, action)
        if kind in {"request_instruction", "object_instruction"}:
            self.s["instruction_requests"][result["request_id"]].update(actor=role, documents=action.get("documents", []),
                                                                       law_ids=action.get("law_ids", []))
        if kind == "advance":
            self.disclose()
        return result
