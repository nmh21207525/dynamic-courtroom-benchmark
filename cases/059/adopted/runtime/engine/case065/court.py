"""Three mandatory rounds with purpose and person limits on the trial record."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.access import COURT, require
from ..case_service_v1.court import Court, JUDGE


JUDICIAL_ACTIONS = frozenset({
    "rule_argument", "rule_evidence", "rule_objection", "rule_motion",
    "answer_clarification", "rule_instruction", "issue_instructions",
})
RULING_TARGETS = {
    "rule_argument": "arguments", "rule_evidence": "offers", "rule_objection": "objections",
    "rule_motion": "motions", "answer_clarification": "clarifications", "rule_instruction": "instruction_requests",
}
LAW_FIELDS = ("legal_id", "title", "text", "effective", "law_cutoff", "effective_basis",
              "historical_version", "application_restrictions")
RULING_FIELDS = {"decision", "ruling_reason", "status", "effect", "blocked_facts", "struck", "correction", "answer"}
PARTICIPATION_EVIDENCE = {
    ("F065_OWNER_ACCOUNT", "taking_observation"): ("A01",),  # SR065-T/S03
    ("F065_OWNER_GUARD", "property_observation"): ("A01",),  # SR065-T/S13
    ("F065_BYSTANDER_ACCOUNT", "transfer_observation"): ("A01", "A02"),  # SR065-T/S06
    ("F065_BYSTANDER_REEXAM", "transfer_qualification"): ("A01", "A02"),  # SR065-T/S09
}


def public_row(row):
    return {key: deepcopy(value) for key, value in row.items() if key not in RULING_FIELDS | {"callback_input"}}


def individual_findings(votes, finding_ids):
    verdict = {}
    for finding in finding_ids:
        decisions = {row["ballot"][finding]["decision"] for row in votes.values()}
        verdict[finding] = next(iter(decisions)) if len(decisions) == 1 else "hung"
    return verdict


def reported_disposition(findings):
    return {"C01": "individual_outcomes_recorded", **findings}


def ballot_within_scope(ballot, choices):
    return set(ballot) == set(choices) and all(row["decision"] in choices[key] for key, row in ballot.items())


class WatchCourt(Court):
    def __init__(self, case):
        super().__init__(case)
        self.persons = self.rules["persons"]
        self.findings = self.rules["finding_ids"]
        self.pending_callback = None
        self.s.update(judicial_receipts=[], instruction_receipts={}, scope_orders={})

    def allowed(self, role):
        actions = super().allowed(role) - {"elect_testimony", "prosecution_statement"}
        if self.s["verdict"] is not None:
            return set()
        stage = self.stage
        if stage["kind"] == "examination" and role == JUDGE:
            actions -= {"rule_evidence", "rule_motion"}
        if role in self.jurors and stage["round"] >= 1:
            actions.add("acknowledge_argument")
            if stage["kind"] == "instructions" and self.s["instructions"]:
                actions.add("acknowledge_instructions")
        return actions

    def party(self, action):
        target = action.get("party", "all")
        require(target in self.persons or target == "all", "Use an available public person identifier.")
        return target

    def jury_evidence(self):
        rows = super().jury_evidence()
        for row in rows:
            row["party"] = self.s["offers"][row["offer_id"]]["party"]
        return rows

    def verdict_choices(self):
        eligible = set()
        for row in self.s["closures"]["r3_ruling"]["evidence"]:
            if row["charge_id"] != "C01":
                continue
            participants = PARTICIPATION_EVIDENCE.get((row["fact"]["fact_id"], row["use"]), ())
            eligible.update(person for person in participants if row["party"] in {"all", person})
        return {key: ["guilty", "not_guilty"] if party in eligible else ["not_guilty"]
                for key, party in self.findings.items()}

    def jury_arguments(self):
        rows = []
        for ident, argument in self.s["arguments"].items():
            state = argument["decision"]
            if state in {"deliver", "exclude"}:
                rows.append(dict(argument_id=ident, actor=argument["actor"], kind=argument["kind"],
                                 charge_id=argument["charge_id"], party=argument["party"],
                                 text=argument["text"] if state == "deliver" else None,
                                 documents=argument["documents"] if state == "deliver" else [],
                                 law_ids=argument["law_ids"] if state == "deliver" else [],
                                 correction=argument["correction"]))
        return rows

    def view(self, session):
        role = self.access.actor(session)
        if role in self.jurors:
            packet = {
                **self.access.role_view(session),
                "allowed_actions": sorted(self.allowed(role)),
                "evidence": self.jury_evidence(), "arguments": self.jury_arguments(),
                "instructions": deepcopy(self.s["instructions"]), "charge": deepcopy(self.charges["C01"]),
                "persons": dict(self.persons), "finding_ids": dict(self.findings),
                "source_notice": "Apply each admitted use and person limit. Counsel submissions are argument. Give independent findings."
            }
            if self.stage["stage_id"] == "r3_verdict":
                packet["verdict_choices"] = self.verdict_choices()
                packet["merits_notice"] = ("Each guilty choice requires admitted evidence bearing on that accused's participation. "
                                           "Weigh the admissible record within its stated uses and apply the burden.")
            return packet
        view = super().view(session)
        if role in COURT:
            view.pop("events", None)
            view["examinations"] = {key: public_row(row) for key, row in self.s["exams"].items()}
            view["request_catalog"] = [
                row for row in view["request_catalog"]
                if self.access.state["stage_index"] >= next(i for i, s in enumerate(self.access.stages)
                                                            if s["stage_id"] == row["earliest_stage"])
            ]
            view.update(
                persons=dict(self.persons), finding_ids=dict(self.findings),
                witness_source_scope={rid: self.access.known_fact_ids(rid) for rid in self.stage["witnesses"]},
                source_person_limits={fid: self.rules["source_parties"][fid] for fid in view["source_uses"]},
                directions=deepcopy(self.instructions), admissible_record=self.jury_evidence(),
                public_motions=list(self.motion_rules.values()) if "file_motion" in self.allowed(role) else []
            )
        return view

    def instruction_plan(self):
        decisions = list(self.s["instruction_requests"].values())
        granted = {row["instruction_id"] for row in decisions if row["decision"] == "give"}
        withdrawn = {row["instruction_id"] for row in decisions if row["decision"] == "withdraw"}
        return [deepcopy(row) for row in self.instructions if row["required"] or row["id"] in granted - withdrawn]

    def instruction_packet(self, role):
        return dict(role=role, stage=self.stage["stage_id"], revision=self.s["issued_revision"],
                    instructions=deepcopy(self.s["instructions"]))

    def judge_target(self, action, ident):
        if action == "issue_instructions":
            return {"directions": self.instruction_plan()}, {}
        row = public_row(self.s[RULING_TARGETS[action]][ident])
        if action == "rule_instruction":
            (direction,) = [i for i in self.instructions if i["id"] == row["instruction_id"]]
            row["directions"] = [deepcopy(direction)]
        if action == "rule_objection":
            original = next((self.s[key][row["target"]] for key in ("exams","offers","arguments")
                             if row["target"] in self.s[key]), None)
            require(original is not None, "The challenged submission is unavailable.")
            return row, public_row(original)
        return row, {}

    def judicial_packet(self, action, ident):
        item, challenged = self.judge_target(action, ident)
        doc_ids = list(dict.fromkeys(key for row in (item, challenged) for key in row.get("documents", [])))
        law_ids = list(dict.fromkeys(key for row in (item, challenged, *item.get("directions", []))
                                    for key in row.get("law_ids", row.get("legal_ids", []))))
        self.cite(JUDGE, {"documents": doc_ids, "law_ids": law_ids})
        return dict(
            role=JUDGE, action=action, target=ident, stage=self.stage["stage_id"], target_record=item,
            challenged_record=challenged, admitted=self.jury_evidence(),
            selected_excerpts=[self.access.fact_view(fid) for fid in item.get("fact_ids", [])],
            challenged_excerpts=[self.access.fact_view(fid) for fid in challenged.get("fact_ids", [])],
            documents=[self.document_receipt(key) for key in doc_ids],
            law=[{field:deepcopy(self.access.laws[key][field]) for field in LAW_FIELDS} for key in law_ids],
            person_ids=list(self.persons),
            notice="Rule on this actual application and the attached record. Preserve individual and purpose limits."
        )

    def document_receipt(self, key):
        return dict(doc_id=key, text=self.access.paths[key].read_text(encoding="utf8"),
                    fact_ids=self.access.docs[key]["fact_ids"], admission_effect="none")

    def judicial_result(self, session, action, ident, payload):
        require(self.pending_callback is not None, "A judicial ruling needs an actual callback receipt.")
        index, call = self.pending_callback
        packet = self.judicial_packet(action, ident)
        reply = {key: payload[key] for key in ("reason","decision") if key in payload}
        require((call["role"], call["tag"], call["context"], call["accepted_response"])
                == (JUDGE, action, packet, reply), "The judge did not receive the current submission and its authorized attachments.")
        require(payload.get("analysis", {}).get("input_sha256") == digest(packet), "Judicial receipt mismatch.")
        if action == "issue_instructions":
            require(all(row["decision"] is not None for row in self.s["instruction_requests"].values()),
                    "Resolve pending direction applications before issuance.")
            self.s["instructions"] = self.instruction_plan()
            self.s["issued_revision"] = self.s["instruction_revision"]
            result = dict(instruction_ids=[row["id"] for row in self.s["instructions"]],
                          revision=self.s["issued_revision"])
        else:
            if action == "rule_instruction" and payload.get("decision") == "withdraw":
                target = self.s["instruction_requests"][ident]["instruction_id"]
                require(all(i["id"] != target or not i["required"] for i in self.instructions),
                        "A required direction remains applicable to the live charge.")
            result = super()._act(session,JUDGE,action,ident,payload)
            if action == "rule_motion" and result["decision"] == "grant_limited":
                motion = self.s["motions"][ident]
                motion["blocked_facts"] = []
                self.s["scope_orders"][ident] = {"use": "attributed_belief", "party": "A02"}
                result.update(blocked_facts=[], permitted_scope=self.s["scope_orders"][ident])
        self.s["judicial_receipts"].append(
            dict(action=action, target=ident, stage=self.stage["stage_id"], request_index=index,
                 input_sha256=digest(packet), decision=reply.get("decision"), reason=reply["reason"],
                 effect=deepcopy(result)))
        return result

    def _act(self, session, role, kind, target, action):
        if kind in JUDICIAL_ACTIONS:
            return self.judicial_result(session, kind, target, action)
        if kind == "offer_exhibit":
            party = self.party(action)
            require(all(party in self.rules["source_parties"].get(fid, ()) for fid in action.get("fact_ids", [])),
                    "The selected evidence is unavailable for that person.")
            out = super()._act(session, role, kind, target, action)
            offer = self.s["offers"][out["offer_id"]]
            offer.update(party=party, documents=list(action.get("documents", [])), law_ids=list(action.get("law_ids", [])))
            return out
        if kind in {"opening","closing"}:
            party = self.party(action)
            out = super()._act(session, role, kind, target, action)
            self.s["arguments"][out["argument_id"]]["party"] = party
            return out
        if kind in {"object","request_instruction","object_instruction"}:
            out = super()._act(session, role, kind, target, action)
            store, ident = ("objections",out["objection_id"]) if kind == "object" else ("instruction_requests",out["request_id"])
            row = self.s[store][ident]
            row.update(documents=list(action.get("documents", [])), law_ids=list(action.get("law_ids", [])),
                       stage=self.stage["stage_id"])
            return out
        if kind == "acknowledge_instructions":
            packet = self.instruction_packet(role)
            require(action.get("analysis", {}).get("input_sha256") == digest(packet), "Current direction receipt mismatch.")
            self.s["instruction_receipts"][role] = dict(input=deepcopy(packet), input_sha256=digest(packet))
            return dict(revision=packet["revision"], input_sha256=digest(packet))
        if kind == "advance":
            sid = self.stage["stage_id"]
            expected = self.rules["required_proof_attempts"].get(sid, [])
            attempted = {row["witness"] for row in self.s["exams"].values() if row["stage"] == sid}
            require(set(expected) <= attempted, "Complete the scheduled witness opportunities before advancing.")
            if self.stage["kind"] == "instructions":
                require(all(self.s["instruction_receipts"].get(r, {}).get("input") == self.instruction_packet(r)
                            for r in self.jurors), "The current directions must reach every actual juror.")
        if kind == "vote_counts":
            votes = action.get("votes")
            require(isinstance(votes, dict) and set(votes) == set(self.findings), "Return a separate ballot for each accused.")
            require(all(isinstance(v,dict) and set(v)=={"decision","reason"} and v["decision"] in {"guilty","not_guilty"}
                        and isinstance(v["reason"],str) and v["reason"].strip() for v in votes.values()),
                    "Give a reasoned independent finding for each accused.")
            packet = self.view(session)
            require(ballot_within_scope(votes, packet["verdict_choices"]),
                    "A guilty choice requires admitted merits evidence applicable to that accused.")
            require(action.get("analysis", {}).get("input_sha256") == digest(packet), "Bind this juror's actual current ballot packet.")
            self.s["votes"][role] = dict(ballot=deepcopy(votes), input=packet, input_sha256=digest(packet))
            return dict(ballot_recorded=True, private=True)
        if kind == "finalize_verdict":
            require(self.stage["stage_id"] == "r3_verdict" and set(self.s["votes"]) == self.jurors,
                    "Record all independent ballots after the three-round hearing.")
            choices = self.verdict_choices()
            require(all(ballot_within_scope(vote["ballot"], choices) for vote in self.s["votes"].values()),
                    "Each guilty ballot must be supported by an applicable admitted merits item.")
            self.s["verdict"] = reported_disposition(individual_findings(self.s["votes"], self.findings))
            return deepcopy(self.s["verdict"])
        return super()._act(session,role,kind,target,action)
