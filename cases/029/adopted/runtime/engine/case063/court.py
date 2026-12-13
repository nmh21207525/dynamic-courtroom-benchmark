"""Count-specific proof, receipt and disposition rules for case 063."""

from copy import deepcopy

from ..case032.primitives import digest, identifiers
from ..case_service_v1.access import COURT, LAWYERS, require
from ..case_service_v1.court import Court
from .access import DEFENDANTS, DEFENSE, JUDGE, STATE, SummonsAccess


FIRST_REST = "r3_state_rest"
FINAL_REST = "r3_full_record"
RECALL = "r3_reporter_recall"
DEFENSE_PROOF = "r3_defense_proof"
FOUNDATIONS = {
    "D063004": {"F063_CHAIR_ORDINARY_POSITIONS"},
    "D063005": {"F063_SECRETARY_OFFICE"},
    "D063006": {"F063_SECRETARY_APRIL_MINUTES"},
    "D063007": {"F063_CLERK_IDENTIFIES_QUALIFICATION"},
    "D063009": {"F063_REPORTER_FIRST_READBACK_PRESENCE", "F063_REPORTER_AVAILABLE_PORTION"},
    "D063015": {"F063_REPORTER_BOOK_IDENTIFICATION", "F063_REPORTER_PUBLIC_LIMITS", "F063_REPORTER_LATER_VOTE"},
}
WRITING_MARKS = {"D063010", "D063011", "D063012", "D063017"}
FIRST_REST_FACTS = {"F063_REPORTER_BOOK_IDENTIFICATION", "F063_REPORTER_PUBLIC_LIMITS", "F063_REPORTER_LATER_VOTE"}
CLERK_SERVICE = {
    "F063_CLERK_SERVICE_PLACES", "F063_CLERK_SERVICE_DATES", "F063_CLERK_NONAPPEARANCE",
}
PERSONAL_SERVICE = {
    "C01": ("R_DEFENDANT_A", {"F063_A_CONSULTATION"}),
    "C02": ("R_DEFENDANT_B", {"F063_B_RESIDENCE_AND_OFFICE", "F063_B_EMPLOYER_RELAY"}),
}
ATTENDANCE_USES = {"document", "independent_attendance_and_qualified_production"}


def examined_facts(exams, stage):
    return {
        evidence["fact_id"]
        for exam in exams.values() if exam["stage"] == stage
        for evidence in exam["callback_input"]["knowledge"]
    }


def missing_proof(closure, charge, summons_fact, scope_orders):
    admitted = [item for item in closure["evidence"] if item["charge_id"] == charge]
    testimony = {(item["source_role"], item["fact"]["fact_id"]) for item in admitted
                 if item["use"] == "witness_testimony"}
    witness, admissions = PERSONAL_SERVICE[charge]
    evidence_of_service = ({("R_INVESTIGATION_CLERK", fact) for fact in CLERK_SERVICE}
                           | {(witness, fact) for fact in admissions})
    gaps = []
    if not any(item["fact"]["fact_id"] == summons_fact and item["use"] in ATTENDANCE_USES for item in admitted):
        gaps.append("operative_summons_missing")
    if not testimony.intersection(evidence_of_service):
        gaps.append("competent_service_missing")
    if any(order["motion"] == "M063_APP_COMMITTEE" and order["charge_id"] == charge and order["remedy"] == "authority_failure"
           for order in scope_orders):
        gaps.append("authorized_attendance_unestablished")
    return gaps


def apply_scope_orders(rows, offers, orders):
    for selected in orders:
        purpose = selected["remedy"]
        if purpose == "limit_inference_from_recalled_record":
            documents, permitted = {"D063015"}, "recorded_recital_and_later_vote"
        elif purpose == "limit_production_inference":
            documents, permitted = {"D063010", "D063011"}, "independent_attendance_and_qualified_production"
        else:
            continue
        for row in rows:
            origin = offers[row["offer_id"]]
            if row["charge_id"] == selected["charge_id"] and documents.intersection(origin["documents"]):
                row["use"] = permitted
    return rows


class SummonsCourt(Court):
    def __init__(self, case):
        super().__init__(case)
        self.access = SummonsAccess(case, self._issuer)
        self.s["access"] = self.access.state
        self.s.update(proof_orders={}, closed_counts={}, terminal_order=None, instruction_receipts={},
                      scope_orders={}, scheduled_examinations=[])
        self.rules = self.access.extension["case_rules"]
        self.rules.update(
            grounds=self.rules["allowed_objection_grounds"],
            request_routes={},
            hearing_stages=sorted({s for item in self.rules["motion_routes"].values() for s in item["stages"]}),
            merits_examination_stages=[s["stage_id"] for s in self.access.stages if s["kind"] == "examination"],
            inquiry_deferred_queues=[],
            source_use_facts={key: list(row["admissible_purposes"]) for key, row in self.access.facts.items()},
            defendant_role="",
        )
        for stage in self.access.stages:
            stage["hearing_only"] = stage["stage_id"] == "pretrial_workspace"

    @property
    def sid(self):
        return self.stage["stage_id"]

    def live_counts(self):
        return [charge for charge in self.charges if charge not in self.s["closed_counts"]]

    def allowed(self, role):
        actions = super().allowed(role)
        if self.s["verdict"] is not None:
            return actions
        if role in LAWYERS:
            actions.discard("elect_testimony")
            if self.stage["kind"] == "motion" and self.sid in self.s["closures"]:
                actions.add("file_motion")
            if self.sid == DEFENSE_PROOF and role == DEFENSE:
                actions.add("elect_testimony")
            if self.stage["witnesses"] and self.sid not in self.s["closures"]:
                actions.add("examine")
            if self.sid not in self.s["closures"]:
                actions.update({"mark_record", "offer_exhibit"})
        if role == JUDGE and self.sid not in self.s["closures"]:
            if self.stage["kind"] in {"ruling", "motion", "examination"}:
                actions.update({"rule_evidence", "rule_motion"})
        if role == JUDGE and self.sid in self.s["closures"]:
            actions.add("rule_motion")
        if role in self.jurors:
            if self.stage["round"] > 0:
                actions.add("acknowledge_argument")
            if self.stage["kind"] == "instructions":
                actions.add("acknowledge_instructions")
        return actions

    def cite(self, role, action, documents=(), laws=(), private=False):
        written = action.get("documents", [])
        legal = action.get("law_ids", [])
        reachable = set(self.access.state["read"][role]) | self.access.state["received"].keys()
        require(identifiers(written) and set(documents) <= set(written) <= reachable,
                "Cite only the documents read and source responses received in this courtroom.")
        require(identifiers(legal) and set(laws) <= set(legal) <= set(self.access.state["law_read"][role]),
                "Cite governing law actually read by this participant.")

    def view(self, session):
        view = super().view(session)
        role = view["role"]
        if role in COURT:
            received = {fid for ids in self.access.state["received"].values() for fid in ids}
            view["source_uses"] = {
                k: use for k, use in view["source_uses"].items()
                if not self.access.facts[k]["source_role"] or k in received
            }
            view["live_counts"] = self.live_counts()
            view["available_motion_ids"] = [
                key for key, item in self.rules["motion_routes"].items() if self.sid in item["stages"]
            ]
            view["examinations"] = {
                key: {**{k: v for k, v in item.items() if k != "callback_input"},
                      "received_facts": [self.access.fact_view(fid) for fid in item["fact_ids"]] if not item.get("struck") else []}
                for key, item in view["examinations"].items()
            }
            view["question_topics"] = {
                w: [{"fact_id": x["fact_id"], "topics": x["topics"]} for x in self.access.topics(w)]
                for w in self.stage["witnesses"]
            }
        if role in self.jurors:
            live = set(self.live_counts())
            view["live_counts"] = sorted(live)
            view["evidence"] = [r for r in view["evidence"] if r["charge_id"] in live]
            view["instructions"] = [r for r in view["instructions"] if set(r["charge_ids"]) & live]
        return view

    def jury_arguments(self):
        return [{
            "argument_id": key, "actor": row["actor"], "kind": row["kind"], "charge_id": row["charge_id"],
            "text": row["text"] if row["decision"] == "deliver" else None,
            "correction": row.get("correction"), "documents": row["documents"], "law_ids": row["law_ids"],
        } for key, row in self.s["arguments"].items()
            if row["charge_id"] in self.live_counts() and row["decision"] in {"deliver", "exclude"}]

    def jury_evidence(self):
        return apply_scope_orders(super().jury_evidence(), self.s["offers"], self.s["scope_orders"].values())

    def answered(self, facts):
        return set(facts) <= {k for ex in self.s["exams"].values() if not ex.get("struck") for k in ex["fact_ids"]}

    def examine(self, role, target, action):
        require(not self.pending() and target in self.stage["witnesses"], "Use an available witness and resolve pending objections.")
        require(target not in DEFENDANTS or DEFENDANTS[target] in self.live_counts(), "That count has ended.")
        fact_ids = action.get("fact_ids", [])
        require(identifiers(fact_ids) and fact_ids and set(fact_ids) <= set(self.access.known_fact_ids(target)),
                "Use the current witness's permitted question topics.")
        self.cite(role, action)
        packet = {
            "role_id": target, "stage": self.sid, "personality": self.access.roles[target]["personality"],
            "question": action["reason"], "knowledge": [self.access.fact_view(k) for k in fact_ids], "unknowns": [],
        }
        reply = self.reader_provider(deepcopy(packet))
        selected = reply.get("fact_ids") if isinstance(reply, dict) else None
        require(identifiers(selected) and set(selected) <= set(fact_ids), "The answer exceeds the particular question's scope.")
        known = [key for key in fact_ids if key in selected]
        self.access.receive(known, self._issuer)
        key = self.identifier("EX", "exams")
        docs = sorted({doc for fid in known for doc in self.access.facts[fid]["doc_ids"]})
        self.s["exams"][key] = {
            "exam_id": key, "actor": role, "witness": target, "question": action["reason"], "documents": docs,
            "fact_ids": known, "phase": "merits", "stage": self.sid, "callback_input": packet,
        }
        event = self.emit("source_answer_received", target, {"exam_id": key, "fact_ids": known})
        for doc, required in FOUNDATIONS.items():
            if self.access.scope[doc]["stage_id"] == self.sid and self.answered(required):
                self.access.activate(doc, event["event_id"], self._issuer)
        return {"exam_id": key, "facts": [self.access.fact_view(fid) for fid in known], "no_answer": not known}

    def mark_record(self, role, target, action):
        allowed = WRITING_MARKS | {"D063016"}
        require(target in allowed and self.access.scope[target]["stage_id"] == self.sid, "Use the identified record in its present window.")
        require(role == (DEFENSE if target == "D063017" else STATE), "The identified offer requires the proper originating side.")
        if target in {"D063010", "D063011"}:
            require(self.answered({"F063_CHAIR_TWO_SIGNATURES"}) or self.answered({"F063_CLERK_SERVICE_PLACES"}),
                    "First identify the writing through its signer or the serving witness.")
        if target == "D063016":
            require(FIRST_REST_FACTS <= examined_facts(self.s["exams"], RECALL),
                    "Complete the actual opportunity to examine the recalled reporter first.")
        event = self.emit("record_identified", role, {"doc_id": target, "reason": action["reason"]})
        self.access.activate(target, event["event_id"], self._issuer)
        return {"doc_id": target, "discovery_only": True}

    def offer(self, role, target, action):
        require(not self.pending(), "Resolve pending objections before a new offer.")
        charge, use = action.get("charge_id"), action.get("use")
        require(charge in self.live_counts(), "Use a currently live public charge ID.")
        key = self.identifier("OF", "offers")
        exam = self.s["exams"].get(action.get("exam_id"))
        if exam is not None:
            require(exam["actor"] == role and exam["stage"] == self.sid and not exam.get("struck"),
                    "Use this party's unstruck examination in the current phase.")
            facts = action.get("fact_ids", [])
            require(identifiers(facts) and facts and set(facts) <= set(exam["fact_ids"]), "Offer only returned source excerpts.")
            documents, witness, exam_id = exam["documents"], exam["witness"], exam["exam_id"]
        else:
            require(target in self.access.scope and self.access.visible(role, target), "First disclose or obtain the written exhibit.")
            rule = self.access.scope[target]
            require(rule["stage_id"] == self.sid and rule["document_fact_ids"] and rule["publication_condition"]["id"],
                    "Use the particular exhibit at the proper offer window.")
            documents, facts, witness, exam_id = [target], rule["document_fact_ids"], role, None
        self.cite(role, action, documents)
        require(all(charge in self.access.scope[doc]["charge_ids"] for doc in documents),
                "The cited source is outside this count's identified scope.")
        require(all(use in self.rules["source_use_facts"][fid] for fid in facts), "Choose a supported evidentiary purpose.")
        self.s["offers"][key] = {
            "actor": role, "exam_id": exam_id, "witness": witness, "fact_ids": list(facts), "documents": documents,
            "charge_id": charge, "use": use, "phase": "merits", "decision": None, "stage": self.sid, "reason": action["reason"],
            "cited_documents": list(action.get("documents", [])), "law_ids": list(action.get("law_ids", [])),
        }
        return {"offer_id": key, "status": "pending"}

    def file_motion(self, session, role, target, action):
        rule = self.rules["motion_routes"].get(target)
        charge = action.get("charge_id")
        require(rule is not None and self.sid in rule["stages"] and charge in self.live_counts(),
                "File on a live public charge within the motion's recognized phase.")
        if target.startswith("M063_DIRECT_"):
            require(target == f"M063_DIRECT_{charge}" and self.sid in self.s["closures"],
                    "A source-linked direction motion opens at the actual proof rest for the selected charge.")
            require(role == DEFENSE, "This is a defense application on the live charge.")
        result = super()._act(session, role, "file_motion", target, action)
        order = self.s["motions"][result["motion_id"]]
        order["charge_id"] = charge
        return {**result, "charge_id": charge}

    def proof_gaps(self, charge):
        closure = self.s["closures"].get(self.sid)
        if closure is None:
            return []
        order = self.rules["charges"][charge]["order_document"]
        document_fact, = self.access.scope[order]["document_fact_ids"]
        return missing_proof(closure, charge, document_fact, self.s["scope_orders"].values())

    def scope_motion(self, key, motion, action):
        options = action.get("analysis") or {}
        target, charge = motion["target"], motion["charge_id"]
        chosen = options.get("remedy")
        choices = {
            "M063_RECORD_LIMIT": {"exclude_offered_record"},
            "M063_VARIANCE": {"nonprejudicial_variance", "preserve_material_variance"},
            "M063_APP_COMMITTEE": {"authority_failure", "limit_inference_from_recalled_record"},
            "M063_PAPER_SCOPE": {"limit_production_inference"},
        }
        require(chosen in choices[target], "Choose a scope effect supported by this motion.")
        output = {"motion": target, "charge_id": charge, "remedy": chosen}
        if chosen == "exclude_offered_record":
            offer = options.get("offer_id")
            row = self.s["offers"].get(offer)
            require(row and row["charge_id"] == charge and self.sid not in self.s["closures"],
                    "Limit a proper live exhibit before closing the proof.")
            row.update(decision="excluded", ruling_reason=action["reason"])
            output["offer_id"] = offer
        self.s["scope_orders"][key] = output
        return output

    def rule_motion(self, target, action):
        motion = self.s["motions"].get(target)
        decision = action.get("decision")
        require(motion and motion["decision"] is None and decision in {"grant", "grant_limited", "deny"},
                "Resolve an identified pending motion and record a supported remedy.")
        charge = motion["charge_id"]
        closure = self.s["closures"].get(self.sid)
        dispositive = motion["target"] == f"M063_DIRECT_{charge}"
        if dispositive:
            require(closure is not None and motion["stage"] == self.sid and charge in self.live_counts()
                    and decision != "grant_limited", "Resolve the timely charge-specific application on its closed proof record.")
        predicate = (action.get("analysis") or {}).get("predicate")
        if dispositive and decision == "grant":
            require(predicate in self.proof_gaps(charge), "A grant requires a verified missing predicate on the actual closed proof.")
        motion.update(decision=decision, ruling_reason=action["reason"])
        result = {"motion_id": target, "charge_id": charge, "decision": decision, "court_reason": action["reason"],
                  "case_disposition": "none"}
        if closure:
            result["closed_record_sha256"] = closure["sha256"]
        if not dispositive and decision != "deny":
            result["scope_effect"] = self.scope_motion(target, motion, action)
        if dispositive:
            self.s["proof_orders"][target] = deepcopy(result)
        if dispositive and decision == "grant":
            result["case_disposition"] = "not_guilty"
            result["missing_predicate"] = predicate
            self.s["proof_orders"][target] = deepcopy(result)
            self.s["closed_counts"][charge] = deepcopy(result)
            if not self.live_counts():
                self.s["verdict"] = {key: self.s["closed_counts"][key]["case_disposition"] for key in self.charges}
                self.s["terminal_order"] = {"stage_id": self.sid, "counts": deepcopy(self.s["closed_counts"])}
        return result

    def ready(self):
        super().ready()
        require(all(o["decision"] is not None for o in self.s["offers"].values()), "Resolve offers before closing proof or the current stage.")

    def close_evidence(self, session, role, action):
        if self.sid == FIRST_REST:
            require(FIRST_REST_FACTS <= examined_facts(self.s["exams"], RECALL),
                    "The recalled reporter's third-round examination opportunity is still pending.")
            decided = {doc for row in self.s["offers"].values() if row["decision"] is not None for doc in row["documents"]}
            required = {"D063016"}
            if self.access.request_open("D063015"):
                required.add("D063015")
            require(required <= decided, "Resolve the qualified practice offer and any founded public readback first.")
        return super()._act(session, role, "close_evidence", None, action)

    def vote(self, session, role, action):
        ballot = action.get("votes")
        require(isinstance(ballot, dict) and set(ballot) == set(self.live_counts()), "Vote once on every currently live count.")
        require(all(isinstance(b, dict) and set(b) == {"decision", "reason"} and b["decision"] in {"guilty", "not_guilty"}
                    and isinstance(b["reason"], str) and b["reason"].strip() for b in ballot.values()),
                "Supply a reasoned decision on each live charge.")
        packet = self.view(session)
        packet_hash = digest(packet)
        require(action.get("analysis", {}).get("input_sha256") == packet_hash, "Bind the private decision to the actual packet.")
        self.s["votes"][role] = {"ballot": deepcopy(ballot), "input": packet, "input_sha256": packet_hash}
        return {"ballot_recorded": True, "private": True}

    def finalize(self):
        require(set(self.s["votes"]) == self.jurors, "Twelve private juror responses are required.")
        results = {charge: row["case_disposition"] for charge, row in self.s["closed_counts"].items()}
        for charge in self.live_counts():
            seen = {row["ballot"][charge]["decision"] for row in self.s["votes"].values()}
            results[charge] = next(iter(seen)) if len(seen) == 1 else "hung"
        self.s["verdict"] = results
        return deepcopy(results)

    def _act(self, session, role, kind, target, action):
        if kind == "examine":
            return self.examine(role, target, action)
        if kind == "mark_record":
            return self.mark_record(role, target, action)
        if kind == "offer_exhibit":
            return self.offer(role, target, action)
        if kind == "file_motion":
            return self.file_motion(session, role, target, action)
        if kind == "rule_motion":
            return self.rule_motion(target, action)
        if kind == "close_evidence":
            return self.close_evidence(session, role, action)
        if kind == "elect_testimony":
            require(target in DEFENDANTS and DEFENDANTS[target] in self.live_counts(), "Choose a still-live defendant.")
            self.access.elect(target, action.get("decision"), self._issuer)
            return {"witness": target, "election": action["decision"]}
        if kind in {"opening", "closing", "prosecution_statement", "object", "ask_judge"}:
            require(action.get("charge_id") in self.live_counts(), "Use a live public charge ID.")
        if kind == "object":
            subject = self.s["offers"].get(target) or self.s["arguments"].get(target)
            if subject is not None:
                require(subject["charge_id"] == action.get("charge_id"), "Use the charge of the actual challenged submission.")
        if kind in {"request_instruction", "object_instruction"}:
            row = next((item for item in self.instructions if item["id"] == target), None)
            require(row and set(row["charge_ids"]) & set(self.live_counts()), "Use a direction for a live count.")
        if kind == "acknowledge_argument":
            return self.receive_argument(role, target, action)
        if kind == "acknowledge_instructions":
            packet = self.instruction_packet(role)
            require(self.s["issued_revision"] is not None and action.get("analysis", {}).get("input_sha256") == digest(packet),
                    "Bind the current instruction receipt to its exact recipient packet.")
            self.s["instruction_receipts"][role] = {"input": packet, "input_sha256": digest(packet)}
            return {"input_sha256": digest(packet), "revision": packet["revision"]}
        if kind == "vote_counts":
            return self.vote(session, role, action)
        if kind == "finalize_verdict":
            return self.finalize()
        if kind == "advance":
            return self.advance()
        result = super()._act(session, role, kind, target, action)
        if kind in {"object", "request_instruction", "object_instruction"}:
            area, key = ("objections", "objection_id") if kind == "object" else ("instruction_requests", "request_id")
            self.s[area][result[key]].update(
                documents=list(action.get("documents", [])), law_ids=list(action.get("law_ids", [])),
            )
        return result

    def argument_packet(self, role, key):
        record = next((item for item in self.jury_arguments() if item["argument_id"] == key), None)
        require(role in self.jurors and record and self.s["arguments"][key]["stage"] == self.sid,
                "Use a currently deliverable argument or correction for this juror.")
        return {"argument_id": key, "view": {"role": role, "stage": self.sid, "arguments": [record]}}

    def receive_argument(self, role, key, action):
        packet = self.argument_packet(role, key)
        src_hash = digest(packet)
        require(action.get("analysis", {}).get("input_sha256") == src_hash, "Bind receipt to the current argument.")
        self.s["receipts"].setdefault(key, {})[role] = {"input_sha256": src_hash, "input": packet}
        self.s["receipt_history"].append({
            "argument_id": key, "role": role, "stage": self.sid, "input_sha256": src_hash, "input": packet,
        })
        return {"argument_id": key, "input_sha256": src_hash}

    def advance(self):
        self.ready()
        require(self.stage["next_stage_id"] != "done", "The judge or jury must enter the lawful disposition.")
        require(all(x["decision"] is not None for x in self.s["motions"].values()), "Settle pending motions before advancement.")
        if self.sid in self.rules["closure_stages"]:
            require(self.sid in self.s["closures"], "Close and bind the actual merits record first.")
        for argument in self.jury_arguments():
            key = argument["argument_id"]
            if self.s["arguments"][key]["stage"] != self.sid:
                continue
            require(all(self.s["receipts"].get(key, {}).get(r, {}).get("input_sha256") == digest(self.argument_packet(r, key))
                        for r in self.jurors), "Deliver the actual arguments and corrections before advancing.")
        if self.stage["kind"] == "instructions":
            require(self.s["instructions"] and self.s["issued_revision"] == self.s["instruction_revision"],
                    "Resolve requests and issue the current controlling directions.")
            require(all(self.s["instruction_receipts"].get(r, {}).get("input_sha256") == digest(self.instruction_packet(r))
                        for r in self.jurors), "Deliver current directions to each actual juror before advancing.")
        self.access.state["stage_index"] += 1
        self.emit("stage_entered", "SYSTEM", {"stage_id": self.sid})
        return {"stage_id": self.sid}

    def instruction_packet(self, role):
        counts = set(self.live_counts())
        directions = [r for r in self.s["instructions"] if set(r["charge_ids"]) & counts]
        return {"role": role, "stage": self.sid, "revision": self.s["issued_revision"], "instructions": deepcopy(directions)}
