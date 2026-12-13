"""Two-round evidence, scope and receipt rules for the warehouse prosecution."""

from copy import deepcopy

from ..case_service_v1.access import require
from ..case_service_v1.court import COURT, JUDGE, LAWYERS, Court
from ..case032.primitives import digest


CLOSURE_STAGE = "r2_ruling"
JURY_STAGE = "r2_verdict"
CHARGE = "C01"
EXCHANGE = "F059_OFFICER_EXCHANGE"
TOLL_FACTS = {"F059_TOLL_DIRECT", "F059_TOLL_CROSS", "F059_TOLL_REEXAM"}
IDENTIFYING_TOLL_FACTS = TOLL_FACTS - {"F059_TOLL_CROSS"}
JUDICIAL_TARGETS = {
    "rule_evidence": "offers",
    "rule_motion": "motions",
    "rule_argument": "arguments",
    "rule_objection": "objections",
    "answer_clarification": "clarifications",
    "rule_instruction": "instruction_requests",
}
LAW_FIELDS = ("legal_id", "title", "text", "effective", "law_cutoff", "historical_version", "application_restrictions")
RETURN_IDS = {
    "offer_exhibit": ("offers", "offer_id"),
    "object": ("objections", "objection_id"),
    "examine": ("exams", "exam_id"),
    "request_instruction": ("instruction_requests", "request_id"),
    "object_instruction": ("instruction_requests", "request_id"),
}


def public_row(row):
    return {key: deepcopy(value) for key, value in row.items() if key != "callback_input"}


def admitted_uses(rows):
    return {(item["fact"]["fact_id"], item["use"]) for item in rows if item["charge_id"] == CHARGE}


def toll_identification_admitted(uses):
    return any((fact, "first_cart_recognition") in uses for fact in IDENTIFYING_TOLL_FACTS)


def admitted_choices(rows):
    """Find a supported proof route. The actual jurors assess its weight."""
    uses = admitted_uses(rows)
    event = ("F059_WAREHOUSE", "warehouse_condition") in uses
    identified = toll_identification_admitted(uses)
    loading = ("F059_WINDOW_LOADING", "removal_observation") in uses
    recovered = any((fact, "recovery_comparison") in uses
                    for fact in ("F059_OWNER_RECOVERY", "F059_OWNER_RECOVERY_CROSS"))
    owner_premises = ("F059_OWNER_ARRIVAL", "recovery_context") in uses
    constable_residence = ("F059_OFFICER_RESIDENCE", "residence_observation") in uses
    recovery_link = recovered and owner_premises and (constable_residence or identified)
    supported = event and (identified and loading or recovery_link)
    return {CHARGE: ["guilty", "not_guilty"] if supported else ["not_guilty"]}


class WarehouseCourt(Court):
    def __init__(self, case):
        super().__init__(case)
        self.pending_callback = None
        self.reader_request_index = None
        self.stage_positions = {stage["stage_id"]: pos for pos, stage in enumerate(self.access.stages)}
        self.s.update(judicial_receipts=[], instruction_receipts={}, scope_orders={}, callback_links={})

    def act(self, session, action, answer=None):
        self.reader_request_index = None
        result = super().act(session, action, answer)
        index = self.reader_request_index if action["action"] == "examine" else None
        if self.pending_callback is not None:
            index = self.pending_callback[0]
        if index is not None:
            key = next(row["event_id"] for row in reversed(self.s["events"]) if row["kind"] == "accepted_action")
            self.s["callback_links"][key] = index
        return result

    def allowed(self, role):
        actions = super().allowed(role) - {"elect_testimony", "prosecution_statement"}
        if self.s["verdict"] is not None:
            return set()
        if role == JUDGE and self.stage["kind"] == "examination":
            actions -= {"rule_evidence", "rule_motion"}
        if role in self.jurors and self.stage["round"]:
            actions.add("acknowledge_argument")
            if self.stage["kind"] == "instructions" and self.s["instructions"]:
                actions.add("acknowledge_instructions")
        if role in LAWYERS and self.stage["stage_id"] in self.s["closures"]:
            actions.discard("file_motion")
        return actions

    def active_laws(self):
        return {key for key, item in self.access.laws.items()
                if item["first_round"] <= self.stage["disclosure_round"]}

    def jury_evidence(self):
        rows = super().jury_evidence()
        context_only = any(item["effect"] == "conversation_context_only" for item in self.s["scope_orders"].values())
        if context_only:
            for row in rows:
                if row["fact"]["fact_id"] == EXCHANGE:
                    row["use"] = "conversation_context_only"
        return rows

    def jury_arguments(self):
        rows = []
        for ident, argument in self.s["arguments"].items():
            decision = argument["decision"]
            if decision not in {"deliver", "exclude"}:
                continue
            issued = decision == "deliver"
            rows.append(dict(
                argument_id=ident, actor=argument["actor"], kind=argument["kind"], charge_id=argument["charge_id"],
                text=argument["text"] if issued else None, correction=argument["correction"],
                documents=argument["documents"] if issued else [], law_ids=argument["law_ids"] if issued else [],
            ))
        return rows

    def verdict_choices(self):
        return admitted_choices(self.s["closures"][CLOSURE_STAGE]["evidence"])

    def view(self, session):
        role = self.access.actor(session)
        if role in self.jurors:
            packet = dict(**self.access.role_view(session), allowed_actions=sorted(self.allowed(role)),
                          charge=deepcopy(self.charges[CHARGE]), evidence=self.jury_evidence(),
                          arguments=self.jury_arguments(), instructions=deepcopy(self.s["instructions"]),
                          source_notice="Apply each allowed evidentiary use. Submissions are argument. Vote independently.")
            if self.stage["stage_id"] == JURY_STAGE:
                packet["verdict_choices"] = self.verdict_choices()
            return packet
        view = super().view(session)
        if role not in COURT:
            return view
        view.pop("events", None)
        view["examinations"] = {key: public_row(row) for key, row in self.s["exams"].items()}
        active_laws = self.active_laws()
        view["legal_catalog"] = [row for row in view["legal_catalog"] if row["legal_id"] in active_laws]
        pos = self.access.state["stage_index"]
        view["request_catalog"] = [row for row in view["request_catalog"]
                                   if role in self.rules["request_routes"][row["doc_id"]]["actors"]
                                   and pos >= self.stage_positions[row["earliest_stage"]]]
        view["witness_source_scope"] = {rid: self.access.known_fact_ids(rid) for rid in self.stage["witnesses"]}
        view["admissible_record"] = self.jury_evidence()
        if self.stage["kind"] == "instructions":
            view["directions"] = self.directions_on_closed_record()
        if "file_motion" in self.allowed(role):
            view["public_motions"] = list(self.motion_rules.values())
        return view

    def directions_on_closed_record(self):
        directions = deepcopy(self.instructions)
        uses = admitted_uses(self.s["closures"][CLOSURE_STAGE]["evidence"])
        if toll_identification_admitted(uses):
            clause = "Weigh the toll-gate identification within the witness's opportunity to recognize the person."
        elif any(fact in TOLL_FACTS for fact, _ in uses):
            clause = "Use the tollkeeper's passages solely for their recorded purposes."
        else:
            return directions
        [participation] = [row for row in directions if row["id"] == "J059_PARTICIPATION"]
        body, authority = participation["text"].split("\n\n", 1)
        participation["text"] = f"{body} {clause}\n\n{authority}"
        return directions

    def directions_to_issue(self):
        requests = self.s["instruction_requests"].values()
        granted = {r["instruction_id"] for r in requests if r["decision"] == "give"}
        withdrawn = {r["instruction_id"] for r in requests if r["decision"] == "withdraw"}
        return [row for row in self.directions_on_closed_record() if row["required"] or row["id"] in granted - withdrawn]

    def instruction_packet(self, role):
        return dict(role=role, stage=self.stage["stage_id"], revision=self.s["issued_revision"],
                    instructions=deepcopy(self.s["instructions"]))

    def judicial_packet(self, action, target):
        related = {}
        if action == "issue_instructions":
            item = {"directions": self.directions_to_issue()}
        else:
            row = self.s[JUDICIAL_TARGETS[action]].get(target)
            require(row is not None, "The requested judicial target is unavailable.")
            item = public_row(row)
        if action == "rule_instruction":
            item["directions"] = [row for row in self.directions_on_closed_record() if row["id"] == item["instruction_id"]]
        if action == "rule_objection":
            challenged = item["target"]
            target_row = next((self.s[key][challenged] for key in ("exams", "offers", "arguments")
                               if challenged in self.s[key]), None)
            require(target_row is not None, "The challenged submission is unavailable.")
            related = public_row(target_row)
        cited = (item, related, *item.get("directions", []))
        docs = list(dict.fromkeys(key for row in cited for key in row.get("documents", [])))
        laws = list(dict.fromkeys(key for row in cited for key in row.get("law_ids", row.get("legal_ids", []))))
        self.cite(JUDGE, {"documents": docs, "law_ids": laws})
        return dict(
            role=JUDGE, action=action, target=target, stage=self.stage["stage_id"],
            target_record=item, challenged_record=related, admitted=self.jury_evidence(),
            documents=[dict(doc_id=k, text=self.access.paths[k].read_text(encoding="utf8"),
                            fact_ids=self.access.docs[k]["fact_ids"]) for k in docs],
            law=[{field: deepcopy(self.access.laws[key][field]) for field in LAW_FIELDS} for key in laws],
            selected_excerpts=[self.access.fact_view(fid) for fid in item.get("fact_ids", [])],
            challenged_excerpts=[self.access.fact_view(fid) for fid in related.get("fact_ids", [])],
        )

    def callback(self, role, tag, context, reply, action):
        require(self.pending_callback is not None, "A current recipient response is required.")
        index, call = self.pending_callback
        require((call["role"], call["tag"], call["context"], call["accepted_response"]) == (role, tag, context, reply),
                "The actual recipient did not receive and answer the current scoped record.")
        require(action.get("analysis", {}).get("input_sha256") == digest(context), "Recipient hash mismatch.")
        return index, call

    def judicial_action(self, session, action, target, data):
        packet = self.judicial_packet(action, target)
        reply = {key: data[key] for key in ("decision", "reason") if key in data}
        index, _ = self.callback(JUDGE, action, packet, reply, data)
        if action == "issue_instructions":
            require(all(row["decision"] is not None for row in self.s["instruction_requests"].values()),
                    "Resolve pending direction applications first.")
            self.s["instructions"] = self.directions_to_issue()
            self.s["issued_revision"] = self.s["instruction_revision"]
            result = dict(instruction_ids=[row["id"] for row in self.s["instructions"]],
                          revision=self.s["issued_revision"])
        else:
            if action == "rule_instruction" and data["decision"] == "withdraw":
                direction_id = self.s["instruction_requests"][target]["instruction_id"]
                require(not any(row["id"] == direction_id and row["required"] for row in self.instructions),
                        "A mandatory C01 direction requires a valid current instruction.")
            result = super()._act(session, JUDGE, action, target, data)
            if action == "rule_motion" and result["decision"] == "grant_limited":
                self.s["motions"][target]["blocked_facts"] = []
                order = dict(fact_id=EXCHANGE, effect="conversation_context_only")
                self.s["scope_orders"][target] = order
                result.update(blocked_facts=[], scope_order=order)
        self.s["judicial_receipts"].append(dict(
            action=action, target=target, stage=self.stage["stage_id"], request_index=index,
            input_sha256=digest(packet), decision=reply.get("decision"), reason=reply["reason"], effect=deepcopy(result),
        ))
        return result

    def apply_instruction_receipt(self, role, data):
        packet = self.instruction_packet(role)
        reply = {"revision": str(packet["revision"])}
        index, _ = self.callback(role, "instruction_receipt", packet, reply, data)
        self.s["instruction_receipts"][role] = dict(
            input=packet, input_sha256=digest(packet), revision=packet["revision"], request_index=index,
        )
        return dict(revision=packet["revision"], input_sha256=digest(packet))

    def check_stage_exit(self):
        stage = self.stage["stage_id"]
        attempted = {row["witness"] for row in self.s["exams"].values() if row["stage"] == stage}
        require(set(self.rules["required_proof_attempts"].get(stage, [])) <= attempted,
                "Give each scheduled witness an actual scoped question before this inquiry ends.")
        if self.stage["kind"] == "instructions":
            receipts = self.s["instruction_receipts"]
            require(set(receipts) == self.jurors and all(
                receipts[role]["input_sha256"] == digest(self.instruction_packet(role)) for role in self.jurors
            ), "Deliver the current directions to each seat before advancing.")

    def release_on_entry(self):
        open_documents = self.access.state["disclosed"]
        added = [doc for doc in self.stage["release_documents"] if doc not in open_documents]
        if added:
            open_documents.extend(added)
            record = dict(stage=self.stage["stage_id"], document_ids=added, roles=sorted(COURT),
                          reason="scheduled_phase_release", admission_effect="none")
            self.access.state["disclosure_events"].append(record)
            self.emit("document_release", "SYSTEM", record, COURT)

    def _act(self, session, role, kind, target, action):
        if kind == "read_law":
            require(target in self.active_laws(), "This authority is unavailable at the current phase.")
        if kind in JUDICIAL_TARGETS or kind == "issue_instructions":
            return self.judicial_action(session, kind, target, action)
        if kind == "advance":
            self.check_stage_exit()
        if kind == "closing":
            closed = self.s["closures"][CLOSURE_STAGE]["evidence"]
            supported = {"D059001"}
            for row in closed:
                supported.update(self.access.facts[row["fact"]["fact_id"]]["doc_ids"])
            require(set(action.get("documents", [])) <= supported, "Cite the charge or the actually admitted record.")
        if kind == "acknowledge_instructions":
            return self.apply_instruction_receipt(role, action)
        if kind == "acknowledge_argument":
            context = dict(argument_id=target, view=self.view(session))
            self.callback(role, "argument_receipt", context, {"argument_id": target}, action)
        elif kind == "vote_counts":
            context = self.view(session)
            votes = action.get("votes")
            require(isinstance(votes, dict) and CHARGE in votes and isinstance(votes[CHARGE], dict)
                    and votes[CHARGE].get("decision") in self.verdict_choices()[CHARGE], "Use an available C01 choice.")
            index, call = self.callback(role, "jury_ballot", context, votes, action)
            choices = call["schema"]["properties"][CHARGE]["properties"]["decision"]["enum"]
            require(choices == context["verdict_choices"][CHARGE], "The juror must receive every allowed C01 choice.")
            result = super()._act(session, role, kind, target, action)
            self.s["votes"][role]["request_index"] = index
            return result
        elif kind == "finalize_verdict":
            require(set(self.s["votes"]) == self.jurors, "All twelve private ballots are required.")
            require(self.jury_evidence() == self.s["closures"][CLOSURE_STAGE]["evidence"],
                    "The closed merits record and final evidence have diverged.")
        result = super()._act(session, role, kind, target, action)
        if kind == "advance":
            self.release_on_entry()
        if kind in RETURN_IDS:
            area, key = RETURN_IDS[kind]
            row = self.s[area][result[key]]
            row["documents"] = list(action.get("documents", []))
            row["law_ids"] = list(action.get("law_ids", []))
        return result
