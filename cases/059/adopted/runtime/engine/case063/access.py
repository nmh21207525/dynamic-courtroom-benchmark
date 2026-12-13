"""Expose only authorized case 063 material and question-specific answers."""

from copy import deepcopy

from ..case_service_v1.access import Access, COURT, LAWYERS, require


CASE_ID = "CA-PILOT-063"
DEFENSE = "R_DEFENSE"
STATE = "R_PROSECUTOR"
JUDGE = "R_JUDGE"
DEFENDANTS = {"R_DEFENDANT_A": "C01", "R_DEFENDANT_B": "C02"}
ADVISER = "R_CONSULTING_ATTORNEY"


class SummonsAccess(Access):
    def __init__(self, case, issuer):
        super().__init__(case, issuer)
        require(self.manifest["case_id"] == CASE_ID, "Use the registered case access policy.")
        self.order = {row["stage_id"]: i for i, row in enumerate(self.stages)}
        rules = self.extension["case_rules"]
        self.routes = rules["exam_routes"]
        self.scope = self.extension["document_extensions"]
        self.state.update(source_available={}, received={}, elections={})

    def has_reached(self, stage_id):
        return self.state["stage_index"] >= self.order[stage_id]

    def visible(self, role, document):
        return (role in COURT and document in self.docs and document in self.state["disclosed"]
                and self.has_reached(self.scope[document]["stage_id"]))

    def request_open(self, doc_id):
        return (
            doc_id in self.scope and self.has_reached(self.scope[doc_id]["stage_id"])
            and doc_id in self.state["source_available"]
            and self.scope[doc_id]["publication_condition"]["condition"] != "actual_received_scope_only"
        )

    def activate(self, doc_id, source_event, issuer):
        require(issuer is self._issuer, "A current court source event is required.")
        require(doc_id in self.scope and self.has_reached(self.scope[doc_id]["stage_id"]),
                "This document is outside its current source window.")
        require(isinstance(source_event, str) and source_event, "Identify the actual foundation or exhibition event.")
        return self.state["source_available"].setdefault(doc_id, source_event)

    def receive(self, fact_ids, issuer):
        require(issuer is self._issuer, "Only the trusted court can record an answer.")
        for key in fact_ids:
            fact = self.facts[key]
            require(fact["source_role"] in self.stage["witnesses"]
                    and key in self.known_fact_ids(fact["source_role"]), "The received fact is outside the current question window.")
            for doc_id in fact["doc_ids"]:
                heard = self.state["received"].setdefault(doc_id, [])
                if key not in heard:
                    heard.append(key)

    def elect(self, witness, decision, issuer):
        require(issuer is self._issuer and witness in DEFENDANTS
                and witness in self.stage["witnesses"] and self.stage["stage_id"] == "r3_defense_proof",
                "A voluntary election for this defendant is available in the defense proof window.")
        require(witness not in self.state["elections"] and decision in {"testify", "decline"}, "Use a single voluntary election.")
        self.state["elections"][witness] = decision

    def topics(self, role):
        if role not in self.stage["witnesses"] or (
            role in DEFENDANTS and self.state["elections"].get(role) != "testify"
        ):
            return []
        return [row for row in self.routes.values() if row["stage_id"] == self.stage["stage_id"] and row["witness"] == role]

    def known_fact_ids(self, role):
        return [entry["fact_id"] for entry in self.topics(role)
                if entry["fact_id"] in self.roles[role]["conditional_fact_ids"]
                and self.facts[entry["fact_id"]]["roles"] == [role]]

    def role_view(self, session):
        view = super().role_view(session)
        if view["role"] in COURT:
            # The request catalog is computed from live authority, not from
            # names of future documents in the production-only case plan.
            view["available_requests"] = [
                {"doc_id": doc, "title": self.docs[doc]["title"]}
                for doc in self.docs if self.request_open(doc) and not self.visible(view["role"], doc)
            ]
            view["heard_materials"] = [
                {"doc_id": key, "fact_ids": list(values)}
                for key, values in self.state["received"].items()
            ]
        return view

    def dispatch(self, session, action):
        role = self.actor(session)
        kind, doc_id = action["action"], action.get("target")
        if kind == "request_discovery":
            require(role in LAWYERS and self.request_open(doc_id), "No request is available for this recipient at this stage.")
            if doc_id not in self.state["disclosed"]:
                event = {
                    "stage": self.stage["stage_id"],
                    "document_ids": [doc_id],
                    "roles": sorted(COURT),
                    "foundation_event": self.state["source_available"][doc_id],
                    "reason": "single_valid_counsel_request",
                    "admission_effect": "none",
                }
                self.state["disclosed"].append(doc_id)
                self.state["disclosure_events"].append(event)
            return {"disclosed": [doc_id], "audience": sorted(COURT), "admission_effect": "none"}
        result = super().dispatch(session, action)
        if kind == "read_document":
            # Discovery of a source document cannot reveal another actor's
            # unelicited private responses from the combined source index.
            result["fact_ids"] = deepcopy(self.scope[doc_id]["document_fact_ids"])
        return result
