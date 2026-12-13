"""Apply case 051's source and stage conditions through the common court."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.access import COURT, LAWYERS, require
from ..case_service_v1.court import DEF, Court as SharedCourt


ELECTION = "r4_election"
RECALL = "r5_search_and_reply"
REQUIRED = {"JI_ENTRY", "JI_POSSESSION", "JI_STATEMENT", "JI_VERDICT"}
CLOSURE_FACTS = {
    "r3_lodgings": {"F02", "F03", "F05", "F07", "F08", "F11", "F13", "F15", "F16", "F17"},
    ELECTION: {"F18", "F19"},
    RECALL: {"F23", "F24"},
}
LINKED_FACTS = (("F02", "F03"), ("F09", "F10"), ("F18", "F19"))


def include_linked_facts(facts):
    if not isinstance(facts, list) or not all(isinstance(item, str) for item in facts):
        return facts
    if len(facts) != len(set(facts)):
        return facts
    groups = {fact: group for group in LINKED_FACTS for fact in group}
    return list(dict.fromkeys(item for fact in facts for item in groups.get(fact, (fact,))))


class Court(SharedCourt):
    def allowed(self, role):
        actions = super().allowed(role)
        actions.discard("request_discovery")
        if self.stage["stage_id"] != ELECTION or self.s.get("election_record"):
            actions.discard("elect_testimony")
        if self.stage["stage_id"] == "r1_opening" and role in self.jurors and self.s["verdict"] is None:
            actions.add("acknowledge_argument")
        return actions

    def disclose(self, document_ids, reason):
        new = [doc for doc in document_ids if doc not in self.access.state["disclosed"]]
        if new:
            self.access.state["disclosed"].extend(new)
            info = {"stage": self.stage["stage_id"], "document_ids": new, "roles": sorted(COURT),
                    "reason": reason, "admission_effect": "none"}
            self.access.state["disclosure_events"].append(info)
            self.emit("source_disclosure", "SYSTEM", info, COURT)

    def view(self, session):
        view = super().view(session)
        actor = self.access.actor(session)
        if actor not in COURT:
            return view
        for exam in view["examinations"].values():
            exam.pop("callback_input", None)
        for argument in view["arguments"].values():
            argument.pop("trap", None)
        view["witness_catalog"] = [{**entry, "source_fact_ids": self.access.known_fact_ids(entry["role_id"])}
                                   for entry in view["witness_catalog"]
                                   if entry["role_id"] != self.rules["defendant_role"] or self.s["defendant_elected"]]
        view["source_catalog"] = {key: {"document_ids": self.access.facts[key]["doc_ids"],
                                       "source_sections": self.access.facts[key]["source_locators"]}
                                  for key in view["source_uses"]}
        if self.stage["kind"] == "instructions":
            view["instruction_catalog"] = self.scoped_directions(self.instructions)
        if actor in LAWYERS:
            view["public_action_contracts"] = {
                "write_artifact": "Supply the required filename and write the text in reason. Cite available sources.",
                "examine": "Supply a listed source reader, current fact IDs, documents read and a scoped question. Linked continuations stay together.",
                "offer_exhibit": "Supply your current examination ID, returned excerpts, permitted use and charge. Include linked continuations.",
                "object": "Identify the opposing target, public charge and ground. Explain the source problem.",
                "request_instruction": "Identify a listed direction and the charge. Cite the legal sources read.",
                "closing": "Identify the charge and cite the actual record and legal sources you use.",
            }
            if "elect_testimony" in view["allowed_actions"]:
                view["public_action_contracts"]["elect_testimony"] = "Record the voluntary choice with decision testify or decline. The earlier quoted record stays available in either branch."
        return view

    def jury_arguments(self):
        delivered = {row["offer_id"] for row in self.jury_evidence()}
        docs = {doc for key in delivered for doc in self.s["offers"][key]["documents"]}
        return [{"argument_id": key, "actor": row["actor"], "kind": row["kind"], "charge_id": row["charge_id"],
                 "text": row["text"] if row["decision"] == "deliver" else None, "correction": row["correction"],
                 "documents": [doc for doc in row["documents"] if doc in docs] if row["decision"] == "deliver" else [],
                 "law_ids": row["law_ids"] if row["decision"] == "deliver" else []}
                for key, row in self.s["arguments"].items() if row["decision"] in {"deliver", "exclude"}]

    def _act(self, session, role, kind, target, action):
        stage = self.stage["stage_id"]
        if kind in {"examine", "offer_exhibit"} and "fact_ids" in action:
            action = {**action, "fact_ids": include_linked_facts(action["fact_ids"])}
        if kind == "elect_testimony":
            require(role == DEF and stage == ELECTION and not self.s.get("election_record"),
                    "The defense makes the voluntary choice at the appointed phase.")
            require("r3_lodgings" in self.s["closures"], "Close the first merits record before the defense election.")
        if kind == "advance" and stage == ELECTION:
            require(self.s.get("election_record"), "Record the voluntary defense choice before proceeding.")
        if kind == "close_evidence" and stage in CLOSURE_FACTS:
            resolved = {fact for offer in self.s["offers"].values() if offer["decision"] for fact in offer["fact_ids"]}
            required = CLOSURE_FACTS[stage]
            if stage == RECALL and "M12" in self.access.state["disclosed"]:
                required = required | {"F28"}
            require(required <= resolved | self.unanswered_presentations(), "Resolve the principal source evidence before closing this record.")
        if kind in {"request_instruction", "object_instruction"}:
            instruction = next((row for row in self.instructions if row["id"] == target), None)
            require(instruction is not None and action.get("charge_id") == "C01", "Use the current direction and charge.")
            self.cite(role, action, laws=instruction["legal_ids"])
        if kind == "rule_instruction" and action.get("decision") == "withdraw":
            require(self.s["instruction_requests"].get(target, {}).get("instruction_id") not in REQUIRED,
                    "Keep the required directions and rule on the requested scope.")
        if kind == "finalize_verdict":
            require(stage == "r5_disposition" and set(self.s["votes"]) == self.jurors,
                    "Complete the five rounds and collect each configured private ballot.")
            require(set(self.rules["closure_stages"]) == set(self.s["closures"]),
                    "Bind every required evidence closure.")
            require(REQUIRED <= {row["id"] for row in self.s["instructions"]}
                    and self.s["instruction_revision"] == self.s["issued_revision"],
                    "Issue the complete operative directions after resolving all requests.")
            require(all(row["input"]["instructions"] == self.s["instructions"] and row["input_sha256"] == digest(row["input"])
                        for row in self.s["votes"].values()), "Bind each private ballot to the issued directions.")
        result = super()._act(session, role, kind, target, action)
        if kind == "elect_testimony":
            self.s["election_record"] = action["decision"]
            if self.s["defendant_elected"]:
                self.disclose(self.rules["voluntary_testimony_documents"][ELECTION], "voluntary_testimony_election")
        if kind in {"request_instruction", "object_instruction"}:
            request = self.s["instruction_requests"][result["request_id"]]
            request.update(charge_id=action["charge_id"], documents=action.get("documents", []), law_ids=action.get("law_ids", []))
        if kind == "issue_instructions":
            self.s["instructions"] = self.scoped_directions(self.s["instructions"])
        if kind == "advance":
            documents = list(self.stage["release_documents"])
            if self.stage["stage_id"] == RECALL and self.sworn_account_given():
                documents.extend(self.rules["voluntary_testimony_documents"][RECALL])
            self.disclose(documents, "scheduled_stage_release")
        return result

    def sworn_account_given(self):
        return self.s["defendant_elected"] and any(
            exam["actor"] == DEF and exam["stage"] == ELECTION and exam["witness"] == self.rules["defendant_role"]
            and "F21" in exam["fact_ids"] and not exam.get("struck") for exam in self.s["exams"].values())

    def scoped_directions(self, directions):
        admitted = {source for row in self.jury_evidence() for source in row["fact"]["source_locators"]}
        scoped = deepcopy(directions)
        for direction in scoped:
            direction["source_locators"] = [source for source in direction["source_locators"] if source in admitted]
        return scoped
