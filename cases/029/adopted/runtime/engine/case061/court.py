"""District-count procedure on the common role-bound service."""

from copy import deepcopy

from ..case032.primitives import digest, identifiers
from ..case_service_v1.access import COURT, LAWYERS, require
from ..case_service_v1.court import DEF, JUDGE, PRO, Court


COUNT = "C01"
STATE_CLOSE = "r2_state_ruling"
FINAL_CLOSE = "r2_final_ruling"
FINAL_JURY = "r2_verdict"
DIRECTED = "M061_SUFFICIENCY"
BOX_ROLE = "R_ACCUSED"
JUDICIAL = {
    "rule_evidence": "offers", "rule_objection": "objections", "rule_motion": "motions",
    "rule_argument": "arguments", "answer_clarification": "clarifications", "rule_instruction": "instruction_requests",
    "issue_instructions": None, "close_evidence": None, "finalize_verdict": None,
}
CALLBACK_TAGS = {
    "examine": "source_reader", "acknowledge_argument": "argument_receipt", "acknowledge_instructions": "instruction_receipt",
    "vote_counts": "jury_ballot", **{action: action for action in JUDICIAL},
}
LAW_FIELDS = ("legal_id", "title", "text", "effective", "law_cutoff", "effective_basis",
              "historical_version", "application_restrictions")
INSTRUCTION_USES = {
    "J061_OFFICE": {"office_record", "office_foundation", "office_service"},
    "J061_RETURN": {"aggregate_return", "civil_result"},
    "J061_PRIOR": {"prior_account"},
    "J061_WORDS": {"reported_exchange", "attributed_words"},
    "J061_CUSTODY": {"custody"},
    "J061_SAMPLE": {"illustrative_layout"},
}


def fid(code):
    return "F061_" + code


def did(number):
    return f"D061{number:03}"


def charge_supported(evidence):
    ids = {row["fact"]["fact_id"] for row in evidence if row["charge_id"] == COUNT}
    office = any(fid(code) in ids for code in ("P57", "P07", "P13", "P22"))
    personal = {fid("P23"), fid("P24")} <= ids
    # The attributed exchange can supply circumstantial support when the
    # actual readout and both sides of the official discrepancy have a basis.
    official_comparison = bool({fid("P10"), fid("P13")} & ids) and bool({fid("P11"), fid("P14")} & ids)
    circumstantial = {fid("P46"), fid("P16")} <= ids and official_comparison
    return office and (personal or circumstantial)


def public_record(row):
    return {k: deepcopy(v) for k, v in row.items() if k != "callback_input"}


class DistrictCourt(Court):
    def __init__(self, case):
        super().__init__(case)
        self.s.update(findings={}, limitations={}, instruction_receipts={}, callback_links={})
        self.callback = None
        self.reader_index = None

    def act(self, session, action, answer=None):
        self.reader_index = None
        result = super().act(session, action, answer)
        index = self.reader_index if action["action"] == "examine" else self.callback[0] if self.callback else None
        if index is not None:
            accepted = next(event for event in reversed(self.s["events"]) if event["kind"] == "accepted_action")
            self.s["callback_links"][accepted["event_id"]] = index
        return result

    def active_laws(self):
        return {lid for lid, row in self.access.laws.items() if row["first_round"] <= self.stage["disclosure_round"]}

    def cite(self, role, action, documents=(), laws=(), private=False):
        super().cite(role, action, documents, laws, private)
        require(set(action.get("law_ids", [])) <= self.active_laws(), "Use law available at the current round.")

    def reveal(self, doc, reason):
        state = self.access.state
        if doc not in state["disclosed"]:
            state["disclosed"].append(doc)
            state["disclosure_events"].append(dict(stage=self.stage["stage_id"], document_ids=[doc], roles=sorted(COURT),
                                                  reason=reason, admission_effect="none"))

    def stage_reached(self, stage):
        order = [row["stage_id"] for row in self.access.stages]
        return order.index(stage) <= self.access.state["stage_index"]

    def allowed(self, role):
        if self.s["verdict"]:
            return set()
        actions = super().allowed(role) - {"request_discovery", "elect_testimony", "file_motion", "acknowledge_argument"}
        stage, kind = self.stage["stage_id"], self.stage["kind"]
        if role in LAWYERS:
            if any(self.stage_reached(r["earliest_stage"]) for r in self.rules["request_routes"].values()):
                actions.add("request_discovery")
            if any(row["earliest_stage"] == stage for row in self.motion_rules.values()) and (stage != STATE_CLOSE or stage in self.s["closures"]):
                actions.add("file_motion")
            if kind == "examination":
                actions.add("offer_document")
            if role == DEF and stage == "r2_defense_proof" and not self.s["defendant_elected"]:
                actions.add("elect_testimony")
        if role == JUDGE and kind == "examination":
            actions -= {"rule_evidence", "rule_motion"}
        if role == JUDGE and kind == "motion":
            actions.add("rule_motion")
        if role in self.jurors:
            if kind in {"opening", "closing"}:
                actions.add("acknowledge_argument")
            if kind == "instructions" and self.s["instructions"]:
                actions.add("acknowledge_instructions")
        return actions

    def jury_evidence(self):
        return [] if self.s["findings"] else super().jury_evidence()

    def jury_arguments(self):
        return [dict(argument_id=key, actor=row["actor"], kind=row["kind"], charge_id=row["charge_id"],
                     text=row["text"] if row["decision"] == "deliver" else None, correction=row["correction"],
                     documents=row["documents"] if row["decision"] == "deliver" else [],
                     fact_ids=row["fact_ids"] if row["decision"] == "deliver" else [],
                     law_ids=row["law_ids"] if row["decision"] == "deliver" else [])
                for key, row in self.s["arguments"].items() if row["decision"] in {"deliver", "exclude"}]

    def verdict_choices(self):
        options = ["not_guilty", "guilty"] if charge_supported(self.jury_evidence()) else ["not_guilty"]
        return {} if self.s["findings"] else {COUNT: options}

    def instruction_sources(self, identifier):
        return {d for row in self.jury_evidence() if row["use"] in INSTRUCTION_USES.get(identifier, ())
                for d in self.access.facts[row["fact"]["fact_id"]]["doc_ids"]}

    def eligible_instructions(self):
        return [row for row in self.instructions if row["required"] or self.instruction_sources(row["id"])]

    def current_directions(self):
        granted = {r["instruction_id"] for r in self.s["instruction_requests"].values() if r["decision"] == "give"}
        withdrawn = {r["instruction_id"] for r in self.s["instruction_requests"].values() if r["decision"] == "withdraw"}
        limited = {r["instruction_id"] for r in self.s["limitations"].values()}
        return [r for r in self.eligible_instructions() if r["required"] or r["id"] in (granted | limited) - withdrawn]

    def instruction_packet(self, role):
        return dict(role=role, stage=self.stage["stage_id"], revision=self.s["issued_revision"],
                    instructions=deepcopy(self.s["instructions"]))

    def view(self, session):
        role = self.access.actor(session)
        if role in self.jurors:
            view = dict(**self.access.role_view(session), allowed_actions=sorted(self.allowed(role)),
                        charges=[deepcopy(self.charges[COUNT])], evidence=self.jury_evidence(), arguments=self.jury_arguments(),
                        instructions=deepcopy(self.s["instructions"]),
                        notice="Give effect to the admitted purposes. Keep the counsel submissions separate from evidence.")
            if self.stage["stage_id"] == FINAL_JURY:
                view["verdict_choices"] = self.verdict_choices()
            return view
        view = super().view(session)
        if role not in COURT:
            return view
        view.pop("events", None)
        view["disclosure_events"] = [r for r in view["disclosure_events"] if role in r["roles"]]
        view["legal_catalog"] = [r for r in view["legal_catalog"] if r["legal_id"] in self.active_laws()]
        view["request_catalog"] = [
            dict(row, title=self.access.docs[row["doc_id"]]["title"])
            for row in view["request_catalog"] if self.stage_reached(row["earliest_stage"])
        ]
        view["examinations"] = {key: public_record(row) for key, row in self.s["exams"].items()}
        view["witness_catalog"] = [r for r in view["witness_catalog"] if r["role_id"] != BOX_ROLE or self.s["defendant_elected"]]
        view["witness_source_scope"] = {r["role_id"]: self.access.known_fact_ids(r["role_id"]) for r in view["witness_catalog"]}
        view["qualification_groups"] = [group for group in self.rules["qualified_groups"] if all(
            any(self.access.visible(role, doc) for doc in self.access.facts[f]["doc_ids"]) for f in group)]
        view["exhibit_catalog"] = [dict(doc_id=d, use=row["exhibit_use"], foundations=row["foundation_fact_ids"])
                                   for d, row in self.access.docs.items() if row["exhibit_use"] and self.access.visible(role, d)
                                   and all(any(self.access.visible(role, doc) for doc in self.access.facts[f]["doc_ids"])
                                           for f in row["foundation_fact_ids"])]
        view["admissible_record"] = self.jury_evidence()
        view["court_findings"] = deepcopy(self.s["findings"])
        view["use_orders"] = deepcopy(self.s["limitations"])
        if "file_motion" in self.allowed(role):
            view["public_motions"] = [public_record(row) for row in self.motion_rules.values() if row["earliest_stage"] == self.stage["stage_id"]]
        if self.stage["kind"] == "instructions":
            view["available_instructions"] = [dict(rule, source_documents=sorted(self.instruction_sources(rule["id"])))
                                               for rule in self.eligible_instructions()]
        return view

    def judicial_packet(self, action, target):
        related = {}
        if action == "issue_instructions":
            item = {"directions": self.current_directions()}
        elif action == "finalize_verdict":
            item = {"votes": {role: row["ballot"] for role, row in self.s["votes"].items()}, "choices": self.verdict_choices()}
        elif action == "close_evidence":
            item = {"stage_to_close": self.stage["stage_id"]}
        else:
            area = JUDICIAL[action]
            require(target in self.s[area], "Use the actual publicly identified pending item.")
            item = public_record(self.s[area][target])
        if action == "rule_objection":
            struck = item["target"]
            related = public_record(next(self.s[area][struck] for area in ("offers", "exams", "arguments") if struck in self.s[area]))
        if action == "rule_instruction":
            item["directions"] = [row for row in self.eligible_instructions() if row["id"] == item["instruction_id"]]
        if action == "rule_motion" and item["target"] == DIRECTED:
            item["closed_record"] = deepcopy(self.s["closures"][STATE_CLOSE])
        rows = [item, related, *item.get("directions", [])]
        docs = list(dict.fromkeys(d for row in rows for d in row.get("documents", [])))
        laws = list(dict.fromkeys(l for row in rows for l in row.get("law_ids", row.get("legal_ids", []))))
        self.cite(JUDGE, dict(documents=docs, law_ids=laws))
        return dict(role=JUDGE, stage=self.stage["stage_id"], action=action, target=target,
                    target_record=item, challenged_record=related, admitted=self.jury_evidence(),
                    documents=[dict(doc_id=d, text=self.access.paths[d].read_text(encoding="utf-8"), fact_ids=self.access.docs[d]["fact_ids"]) for d in docs],
                    law=[{field: deepcopy(self.access.laws[lid][field]) for field in LAW_FIELDS} for lid in laws],
                    selected_excerpts=[self.access.fact_view(f) for f in item.get("fact_ids", [])],
                    challenged_excerpts=[self.access.fact_view(f) for f in related.get("fact_ids", [])])

    def receive(self, role, tag, packet, action):
        require(self.callback, "The action needs the actual current recipient response.")
        _, exchange = self.callback
        require((exchange["role"], exchange["tag"], exchange["context"]) == (role, tag, packet)
                and action.get("analysis", {}).get("input_sha256") == digest(packet)
                and all(action.get(key) == value for key, value in exchange["accepted_response"].items()),
                "The action and its required attachments or options differ from the actual recipient exchange.")
        return exchange

    def linked_facts(self, ids):
        current = set(ids)
        next_ids = []
        grouped = {f: group for group in self.rules["qualified_groups"] for f in group}
        for fid_ in ids:
            group = grouped.get(fid_, [fid_])
            next_ids.extend(f for f in group if f not in next_ids)
        require(set(next_ids) == current, "Include the linked readback and qualification in their supplied order.")
        return next_ids

    def motion_options(self, item):
        motion = self.s["motions"][item]
        if motion["target"] == "M061_FACE":
            return ["deny"]
        if motion["target"] == DIRECTED:
            return ["deny"] if charge_supported(self.s["closures"][STATE_CLOSE]["evidence"]) else ["grant"]
        return ["grant_limited", "deny"]

    def instruction_options(self, target):
        row = self.s["instruction_requests"][target]
        instruction = next(i for i in self.instructions if i["id"] == row["instruction_id"])
        if row["kind"] == "object_instruction":
            return ["retain"] if instruction["required"] else ["retain", "withdraw"]
        return ["give", "deny"]

    def offer_document(self, role, target, action):
        require(not self.pending(), "Resolve current objections before presenting an exhibit.")
        require(target in self.access.docs and self.access.visible(role, target), "Use a current disclosed document.")
        doc = self.access.docs[target]
        use = doc["exhibit_use"]
        require(use and action.get("use") == use and action.get("charge_id") == COUNT, "Use the supported purpose on C01.")
        exam_id = action.get("exam_id")
        exam = self.s["exams"].get(exam_id)
        require(exam and not exam.get("struck") and set(exam["fact_ids"]) & set(doc["foundation_fact_ids"]),
                "Attach an actual applicable foundation from the hearing record.")
        facts = doc["document_fact_ids"]
        require(action.get("fact_ids") == facts, "Preserve the complete source unit, its attribution and any continuation.")
        self.cite(role, action, [target, *exam["documents"]])
        identifier = self.identifier("OF", "offers")
        self.s["offers"][identifier] = dict(actor=role, exam_id=exam_id, exhibit=target, witness=exam["witness"],
            fact_ids=facts, documents=list(action["documents"]), law_ids=list(action.get("law_ids", [])),
            charge_id=COUNT, use=use, phase="merits", decision=None, stage=self.stage["stage_id"], reason=action["reason"])
        return dict(offer_id=identifier, status="pending")

    def check_exit(self):
        stage = self.stage["stage_id"]
        required = set(self.rules["required_proof_attempts"].get(stage, ()))
        attempted = {row["witness"] for row in self.s["exams"].values() if row["stage"] == stage and row["actor"] == PRO}
        require(required <= attempted, "Complete the scheduled State examination opportunities.")
        if self.stage["kind"] == "motion":
            require(all(row["decision"] is not None for row in self.s["motions"].values()), "Resolve the actual pleading application.")
        if self.stage["kind"] == "instructions":
            require(set(self.s["instruction_receipts"]) == self.jurors
                    and all(self.s["instruction_receipts"][role] == self.instruction_packet(role) for role in self.jurors),
                    "Every seat must receive the current directions.")
        if self.stage["kind"] == "closing":
            motions = [row for row in self.s["arguments"].values() if row["stage"] == stage]
            require(any(r["actor"] == PRO for r in motions), "Complete the State's received closing opportunity.")

    def _act(self, session, role, kind, target, action):
        stage = self.stage["stage_id"]
        if kind in JUDICIAL:
            self.receive(role, kind, self.judicial_packet(kind, target), action)
        if kind == "read_law":
            require(target in self.active_laws(), "Authority unavailable to this recipient or round.")
        if kind == "elect_testimony":
            result = super()._act(session, role, kind, target, action)
            if self.s["defendant_elected"]:
                for doc, row in self.access.docs.items():
                    if row["release_route"] == "voluntary_testimony":
                        self.reveal(doc, "voluntary_testimony")
            return result
        if kind == "examine":
            raw = action.get("fact_ids", [])
            require(identifiers(raw) and raw == self.linked_facts(raw), "Use the complete ordered question scope.")
            return super()._act(session, role, kind, target, action)
        if kind == "offer_exhibit":
            facts = action.get("fact_ids", [])
            require(identifiers(facts) and facts == self.linked_facts(facts), "Keep a qualified answer complete and ordered.")
            result = super()._act(session, role, kind, target, action)
            offer = self.s["offers"][result["offer_id"]]
            offer.update(law_ids=list(action.get("law_ids", [])), documents=list(action["documents"]))
            return result
        if kind == "offer_document":
            return self.offer_document(role, target, action)
        if kind == "file_motion":
            rule = self.motion_rules.get(target)
            require(rule and rule["earliest_stage"] == stage and action.get("charge_id") == COUNT,
                    "File the named application for C01 at its authorized hearing.")
            if target == "M061_RETURN":
                require(set(action.get("documents", [])) & {did(n) for n in (5, 6, 7, 8, 9)}, "Identify an official return or civil order.")
            result = super()._act(session, role, kind, target, action)
            self.s["motions"][result["motion_id"]]["charge_id"] = COUNT
            return result
        if kind == "rule_motion":
            require(action.get("decision") in self.motion_options(target), "Use the legally available decision for the received record.")
            result = super()._act(session, role, kind, target, action)
            motion = self.s["motions"][target]
            if result["decision"] == "grant":
                finding = dict(motion_id=target, decision="not_guilty", state_record_sha256=self.s["closures"][STATE_CLOSE]["sha256"])
                self.s["findings"][COUNT] = finding
                result.update(case_disposition="not_guilty", charge_id=COUNT)
            elif result["decision"] == "grant_limited":
                instruction = "J061_OFFICE" if motion["target"] == "M061_OFFICE" else "J061_RETURN"
                order = dict(instruction_id=instruction, sources=motion["documents"], authority=motion["law_ids"])
                self.s["limitations"][target] = order
                result["use_order"] = order
            return result
        if kind in {"opening", "closing"}:
            facts = action.get("fact_ids", [])
            require(identifiers(facts), "Use valid current fact identifiers.")
            if kind == "opening":
                require(not facts, "An opening previews a position. It supplies no evidence.")
            else:
                admitted = {row["fact"]["fact_id"] for row in self.jury_evidence()}
                require(set(facts) <= admitted and self.linked_facts(facts) == facts,
                        "Use only admitted, properly scoped and qualified facts in the closing submission.")
                require(set(action.get("documents", [])) <= {d for f in facts for d in self.access.facts[f]["doc_ids"]},
                        "Attach only material supporting actually used admitted facts.")
            result = super()._act(session, role, kind, target, action)
            self.s["arguments"][result["argument_id"]]["fact_ids"] = facts
            return result
        if kind in {"request_instruction", "object_instruction", "object"}:
            if kind == "request_instruction":
                choices = {row["id"]: row for row in self.eligible_instructions()}
                require(target in choices, "The requested direction requires an applicable purpose.")
                self.cite(role, action, laws=choices[target]["legal_ids"])
                if target not in {"J061_ELEMENTS", "J061_BURDEN"}:
                    require(set(action.get("documents", [])) & self.instruction_sources(target),
                            "Identify an actual admitted source to which the requested direction applies.")
            result = super()._act(session, role, kind, target, action)
            row = self.s["objections"][result["objection_id"]] if kind == "object" else self.s["instruction_requests"][result["request_id"]]
            row.update(stage=stage, documents=list(action.get("documents", [])), law_ids=list(action.get("law_ids", [])))
            return result
        if kind == "rule_instruction":
            require(action.get("decision") in self.instruction_options(target), "Preserve the required directions for C01.")
        if kind == "issue_instructions":
            require(all(row["decision"] is not None for row in self.s["instruction_requests"].values()), "Decide the pending instruction requests.")
            self.s["instructions"] = deepcopy(self.current_directions())
            self.s["issued_revision"] = self.s["instruction_revision"]
            self.s["instruction_receipts"].clear()
            return dict(instruction_ids=[r["id"] for r in self.s["instructions"]], revision=self.s["issued_revision"])
        if kind == "acknowledge_instructions":
            packet = self.instruction_packet(role)
            self.receive(role, "instruction_receipt", packet, action)
            self.s["instruction_receipts"][role] = packet
            return dict(revision=packet["revision"], input_sha256=digest(packet))
        if kind == "acknowledge_argument":
            self.receive(role, "argument_receipt", dict(argument_id=target, view=self.view(session)), action)
        if kind == "vote_counts":
            packet = self.view(session)
            exchange = self.receive(role, "jury_ballot", packet, action)
            decision = exchange["schema"]["properties"]["votes"]["properties"][COUNT]["properties"]["decision"]
            require(decision["enum"] == self.verdict_choices()[COUNT]
                    and action["votes"][COUNT]["decision"] in decision["enum"], "Use the actual lawful count choices.")
        if kind == "finalize_verdict":
            require(set(self.s["votes"]) == self.jurors, "Twelve actual ballots are required.")
        if kind == "advance":
            self.check_exit()
            if self.s["findings"]:
                self.ready()
                require(stage == STATE_CLOSE and stage in self.s["closures"], "A court disposition follows the completed State record in round two.")
                self.s["verdict"] = {COUNT: self.s["findings"][COUNT]["decision"]}
                self.emit("court_final_disposition", role, dict(findings=self.s["findings"], round=2))
                return dict(stage_id="done", findings=self.s["verdict"])
            result = super()._act(session, role, kind, target, action)
            for doc in self.stage["release_documents"]:
                self.reveal(doc, "scheduled_hearing")
            return result
        return super()._act(session, role, kind, target, action)
