"""Scope the shared court service to the 031 trial and its two defendants."""
from __future__ import annotations

import copy
from pathlib import Path

from ..case032.primitives import COURT as SHARED_COURT, digest, identifiers
from ..case_service_v1.access import read, require
from ..case_service_v1.court import Court

from .access import CO_COUNSEL, DEFENSE, JUDGE, STATE, IndictmentAccess

DEFENDANT_A = "R_DEFENDANT_A"
DEFENDANT_B = "R_DEFENDANT_B"
FACIAL_SUBMISSION = "r1_facial_submission"
FACIAL_RULING = "r1_facial_ruling"
APPOINTMENT = "r1_counsel_status"
APPEARANCE = "r2_co_defendant_appearance"
IDENTIFICATION = "r4_inside_rail_identification"
ID_RELIEF = "r4_identification_relief"
BOOKING = "r4_booking_cards"
REBUTTAL = "r4_rebuttal_foundation"
COMPLAINT = "r4_complaint_read_and_checked"
STATE_REST = "r4_state_rest_and_motions"
FINAL_CLOSE = "r4_final_close"
CLOSING = "r4_closing_arguments"
INSTRUCTIONS = "r4_instructions"
LATE_RELIEF = "r4_late_preservation"
CLOSURES = {STATE_REST, FINAL_CLOSE}
JURY_USES = {"merits", "impeachment", "credibility"}
STATE_PRESENTATION = {
    1: ({"D031012","D031021"}, {"D031034","D031036","D031037"}, {"D031046","D031054"}),
    2: ({"D031021","D031046"}, {"D031036","D031037","D031054"}, {"D031044","D031045","D031054"}),
    3: ({"D031015","D031017","D031104"}, {"D031018","D031020"}, {"D031047","D031048","D031049"}),
}


class IndictmentCourt(Court):
    def __init__(self, case):
        self.case = Path(case)
        self._issuer = object()
        self.access = IndictmentAccess(case, self._issuer)
        self.manifest = self.access.manifest
        self.rules = self.access.rules
        self.charges = {r["charge_id"]: r for r in self.manifest["charges"]}
        self.jurors = frozenset(self.rules["jurors"])
        self.motion_rules = {r["motion_id"]: r for r in read(self.case / "world/motion_rules.json")}
        self.instructions = read(self.case / "world/jury_instructions.json")["instructions"]
        self.traps = {r["trap_id"]: r for r in read(self.case / "world/traps.json")}
        self.reader_provider = lambda packet: {"fact_ids": [f["fact_id"] for f in packet["knowledge"]]}
        self.s = {
            "access": self.access.state, "events": [], "head": "0" * 64, "exams": {}, "offers": {},
            "motions": {}, "objections": {}, "arguments": {}, "clarifications": {}, "instructions": [],
            "instruction_requests": {}, "instruction_revision": 0, "issued_revision": None,
            "instruction_receipts": {}, "corrections": {}, "correction_receipts": {},
            "closures": {}, "artifacts": {}, "receipts": {},
            "receipt_history": [], "votes": {}, "verdict": None, "defense_actions": 0,
            "hours_used": 0, "slots_used": {}, "strikes": [], "struck_facts": {},
            "court_orders": {}, "count_changes": {}, "sufficiency": {}, "temporary_assignment": False,
            "jury_sworn": False, "complaint_mark": None, "identification_return": [],
            "termination_pending": None, "termination": None, "remedy_receipts": {},
        }
        self.emit("stage_entered", "SYSTEM", {"stage_id": self.stage["stage_id"]})

    @property
    def sid(self):
        return self.stage["stage_id"]

    def emit(self, kind, actor, data, audience=None):
        private_receipts = {"acknowledge_correction","acknowledge_instructions","acknowledge_remedy"}
        if kind in private_receipts or kind == "accepted_action" and data.get("action") in private_receipts:
            audience = {actor}
        if audience is None or frozenset(audience) == frozenset(SHARED_COURT):
            audience = self.access.active_court
        return super().emit(kind, actor, data, audience)

    def live_counts(self):
        return [count for count in self.charges if count not in self.s["court_orders"]]

    def represented_counts(self, role):
        if role not in self.access.active_counsel:
            return []
        if role == STATE or self.access.state["joint_scope"]:
            return self.live_counts()
        party = "defendant_a" if role == DEFENSE else "defendant_b"
        parties = {party}
        if role == DEFENSE and self.s["temporary_assignment"] and not self.access.state["counsel_b_present"]:
            parties.add("defendant_b")
        return [count for count in self.live_counts() if self.charges[count]["party"] in parties]

    def counsel_for_defendant(self, role, defendant):
        party = "defendant_a" if defendant == DEFENDANT_A else "defendant_b"
        return any(self.charges[count]["party"] == party for count in self.represented_counts(role))

    def available_motion_rules(self):
        return [rule for rule in self.motion_rules.values() if self.sid in rule["stages"]]

    def available_instruction(self, instruction):
        if not set(instruction["charge_ids"]) & set(self.live_counts()):
            return False
        condition = instruction["condition"]
        if condition == "live_count":
            return True
        actual_evidence = self.jury_evidence()
        if condition == "admitted_credit_evidence":
            return any(item["use"] == "credibility" for item in actual_evidence)
        if condition == "admitted_complaint_for_impeachment":
            return any(item["fact"]["fact_id"] == self.rules["complaint_quote_fact_id"]
                       and item["use"] == "impeachment" for item in actual_evidence)
        return False

    def allowed(self, role):
        if self.s["verdict"] is not None or self.s["termination"]:
            return set()
        kind = self.stage["kind"]
        result = set()
        if role in self.access.active_court:
            if self.access.visible_law(role):
                result |= {"read_document", "read_law"}
            if self.s["termination_pending"]:
                if role == JUDGE:
                    result.add("finalize_termination")
                else:
                    result.add("acknowledge_remedy")
                return result
        if role in self.access.active_counsel:
            result |= {"ask_judge", "object"}
            if role == DEFENSE:
                result.add("write_artifact")
            if any(self.access.route_ready(route) and role in route["actors"]
                   and document not in self.access.state["disclosed"]
                   for document, route in self.rules["request_routes"].items()):
                result.add("request_discovery")
            if any(set(rule["charge_ids"]) & set(self.represented_counts(role))
                   for rule in self.available_motion_rules()):
                result.add("file_motion")
            if any(m["decision"] is None and role in self.response_roles(m)
                   and role not in m["responses"] for m in self.s["motions"].values()):
                result.add("respond_motion")
            if self.stage["witnesses"] and self.sid not in self.s["closures"]:
                result |= {"examine", "offer_exhibit"}
            if kind in {"opening", "closing"}:
                result.add(kind)
            if role == STATE and any(trap["phase"] == self.sid for trap in self.traps.values()):
                result.add("prosecution_statement")
            if self.sid == REBUTTAL:
                result.add("mark_record")
            if self.sid == COMPLAINT:
                result.add("offer_record")
            if self.sid in CLOSURES and self.sid in self.s["closures"]:
                result.add("move_sufficiency")
            if self.sid in {INSTRUCTIONS, LATE_RELIEF}:
                result |= {"request_instruction", "object_instruction"}
            for defendant, stage in self.rules["testimony_election_stages"].items():
                if self.sid == stage and role != STATE and self.counsel_for_defendant(role, defendant):
                    result.add("elect_testimony")
        if role == JUDGE:
            result |= {"rule_objection", "rule_argument", "answer_clarification"}
            if self.sid != FACIAL_SUBMISSION:
                result |= {"rule_evidence", "rule_motion"}
            if self.sid == APPOINTMENT:
                result |= {"assign_counsel", "swear_jury"}
            if self.sid == APPEARANCE:
                result.add("record_appearance")
            if self.sid in CLOSURES:
                result |= {"close_evidence", "rule_sufficiency"}
            if self.sid in {INSTRUCTIONS, LATE_RELIEF}:
                result |= {"rule_instruction", "issue_instructions"}
            result.add("finalize_verdict" if kind == "jury" else "advance")
        if role in self.jurors and self.s["jury_sworn"]:
            result.add("acknowledge_argument")
            if self.s["termination_pending"]:
                return {"acknowledge_remedy"}
            if self.s["corrections"]:
                result.add("acknowledge_correction")
            if self.s["issued_revision"] is not None:
                result.add("acknowledge_instructions")
            if kind == "jury" and role not in self.s["votes"]:
                result.add("vote_counts")
        return result

    def view(self, session):
        role = self.access.actor(session)
        result = self.access.role_view(session)
        result["allowed_actions"] = sorted(self.allowed(role))
        if role in self.access.active_court:
            actual_exams = {}
            for identifier, exam in self.s["exams"].items():
                fields = ("exam_id","actor","witness","question","documents","fact_ids","stage","phase")
                actual_exams[identifier] = {key: copy.deepcopy(exam[key]) for key in fields}
                actual_exams[identifier]["facts"] = [self.access.fact_view(f) for f in exam["fact_ids"]]
            visible_instructions = [
                {"id": i["id"], "charge_ids": [k for k in i["charge_ids"] if k in self.live_counts()],
                 "legal_ids": i["legal_ids"], "text": i["text"]}
                for i in self.instructions if self.sid in {INSTRUCTIONS,LATE_RELIEF} and self.available_instruction(i)
            ]
            result.update(
                charges=copy.deepcopy(list(self.charges.values())),
                live_charge_ids=self.live_counts(), represented_charge_ids=self.represented_counts(role),
                count_changes=copy.deepcopy(self.s["count_changes"]), court_orders=copy.deepcopy(self.s["court_orders"]),
                witness_catalog=[{"role_id": w, "display_name": self.access.roles[w]["display_name"]}
                                 for w in self.stage["witnesses"] if self.access.known_fact_ids(w)],
                obligation=self.rules["phase_obligations"].get(self.sid),
                objection_fields=["target","basis","charge_id","reason"],
                objection_grounds=list(self.rules["grounds"]),
                source_uses={f: list(uses) for f, uses in self.rules["source_use_facts"].items()
                             if any(self.access.visible(role, d) for d in self.access.facts[f]["doc_ids"])},
                available_motions=copy.deepcopy(self.available_motion_rules()),
                available_instructions=visible_instructions, examinations=actual_exams,
                testimony_elections=copy.deepcopy(self.access.state["testimony_elections"]),
                motions=copy.deepcopy(self.s["motions"]), objections=copy.deepcopy(self.s["objections"]),
                offers=copy.deepcopy(self.s["offers"]), arguments=copy.deepcopy(self.s["arguments"]),
                clarifications=copy.deepcopy(self.s["clarifications"]),
                instruction_requests=copy.deepcopy(self.s["instruction_requests"]),
                current_instructions=copy.deepcopy(self.s["instructions"]),
                closures={k: {"sha256": v["sha256"], "count_ids": v["count_ids"]} for k,v in self.s["closures"].items()},
                sufficiency=copy.deepcopy(self.s["sufficiency"]),
                termination_pending=copy.deepcopy(self.s["termination_pending"]),
                events=[copy.deepcopy(e) for e in self.s["events"] if role in e["audience"]],
            )
            if self.sid == REBUTTAL and "D031081" in self.access.state["read"][role]:
                result["eligible_exhibit_mark"] = {"name": "S. 2", "document_id": self.rules["complaint_document_id"]}
            if role == DEFENSE:
                result["task"] = (self.case / "world/task.md").read_text(encoding="utf-8")
        elif role in self.jurors:
            result.update(
                live_charge_ids=self.live_counts(), evidence=self.jury_evidence(), arguments=self.jury_arguments(),
                instructions=copy.deepcopy(self.s["instructions"]),
                corrections=copy.deepcopy(list(self.s["corrections"].values())),
                remedy=self.remedy_packet(role) if self.s["termination_pending"] else None,
                source_notice="Use your received evidence, current directions and separately delivered argument.",
            )
        return result

    def require_target(self, role, arguments):
        count = arguments.get("charge_id")
        require(count in self.represented_counts(role), "Use a live count within current counsel authority.")
        return count

    def returned(self):
        return {fact for exam in self.s["exams"].values() for fact in exam["fact_ids"]}

    def examine(self, role, witness, args):
        require(not self.pending(), "Resolve the pending objection before the next question.")
        require(witness in self.stage["witnesses"], "This witness is unavailable in the current phase.")
        if witness in self.rules["defendant_roles"]:
            require(self.access.state["testimony_elections"].get(witness) == "testify",
                    "A separate voluntary election is required.")
        facts = args.get("fact_ids", [])
        require(identifiers(facts) and facts and set(facts) <= set(self.access.known_fact_ids(witness)),
                "Use only currently authorized fact identifiers for this witness.")
        require(not set(facts) & self.s["struck_facts"].keys(), "A current ruling excludes that part.")
        documents = sorted({d for fact in facts for d in self.access.facts[fact]["doc_ids"]})
        self.cite(role, args, documents)
        ordered = self.rules["ordered_identification_return"]
        current = [f for f in facts if f in ordered]
        prior = self.s["identification_return"]
        new = [f for f in current if f not in prior]
        if self.sid == IDENTIFICATION and current:
            require(current == sorted(current,key=ordered.index) and
                    new == ordered[len(prior):len(prior) + len(new)],
                    "Preserve the ordered identification choices and qualifications.")
        packet = {
            "role_id": witness, "stage": self.sid, "personality": self.access.roles[witness]["personality"],
            "question": args["reason"], "knowledge": [self.access.fact_view(f) for f in facts],
            "unknowns": [], "notice": "Return only the attributed answers selected by the current question.",
        }
        reply = self.reader_provider(copy.deepcopy(packet))
        selected = reply.get("fact_ids") if isinstance(reply, dict) else None
        require(identifiers(selected) and set(selected) <= set(facts), "A reader response exceeded the question scope.")
        selected = [fact for fact in facts if fact in selected]
        if current:
            returned = [fact for fact in selected if fact in new]
            require(returned == new[:len(returned)], "Retain the sequence of the returned identification evidence.")
            prior.extend(returned)
        identifier = self.identifier("EX", "exams")
        self.s["exams"][identifier] = {
            "exam_id": identifier, "actor": role, "witness": witness, "question": args["reason"],
            "documents": documents, "fact_ids": selected, "stage": self.sid, "phase": "merits",
            "callback_input": packet,
        }
        return {"exam_id": identifier, "facts": [self.access.fact_view(f) for f in selected], "no_answer": not selected}

    def file_motion(self, role, target, args):
        rule = self.motion_rules.get(target)
        require(rule and self.sid in rule["stages"], "Use a motion available in the present procedural window.")
        count = self.require_target(role, args)
        require(count in rule["charge_ids"], "This motion does not cover the selected count.")
        self.cite(role, args, rule["requires_read"], rule["legal_ids"])
        if target in {"refresh_booking_b","refresh_booking_c"}:
            require(set(self.rules["evidence_foundation"][target]) <= self.returned(),
                    "Return the officer's actual foundation and need before requesting use.")
        if target == "identification_mistrial":
            require(self.s["identification_return"] == self.rules["ordered_identification_return"],
                    "Use the completed present identification exchange.")
        if target == "restore_occupation_answer":
            targets = self.rules["named_source_effects"]["general_occupation_answer"]
            require(set(targets) <= self.s["struck_facts"].keys(), "Identify the actual earlier strike.")
        key = self.identifier("MO", "motions")
        self.s["motions"][key] = {
            "actor": role, "target": target, "charge_id": count, "documents": list(args.get("documents", [])),
            "law_ids": list(args.get("law_ids", [])), "reason": args["reason"], "decision": None,
            "stage": self.sid, "blocked_facts": [], "responses": {}, "response_windows": {},
            "filing_assent": (
                target in {"headquarters_stipulation","shared_client_scope"} and
                args.get("analysis", {}).get("assent") is True
            ),
        }
        return {"motion_id": key, "status": "pending", "charge_id": count}

    def respond_motion(self, role, target, args):
        row = self.s["motions"].get(target)
        require(row and row["decision"] is None and role in self.response_roles(row)
                and role not in row["responses"],
                "Respond once to an actual opposing motion before decision.")
        self.cite(role, args)
        row["responses"][role] = {
            "reason": args["reason"], "documents": args.get("documents", []), "law_ids": args.get("law_ids", []),
            "assent": (
                row["target"] in {"headquarters_stipulation","shared_client_scope"} and
                args.get("analysis", {}).get("assent") is True
            ),
        }
        return {"motion_id": target, "response_received": True, "response_role": role,
                "assent": row["responses"][role]["assent"]}

    def declared_assents(self, row):
        roles = {role for role, response in row["responses"].items() if response.get("assent") is True}
        if row.get("filing_assent") is True:
            roles.add(row["actor"])
        return roles

    def agreement_roles(self, row):
        if row["target"] == "shared_client_scope":
            return {DEFENSE, CO_COUNSEL}
        require(row["target"] == "headquarters_stipulation", "Use the current stipulation or representation request.")
        return {STATE, DEFENSE if self.charges[row["charge_id"]]["party"] == "defendant_a" else CO_COUNSEL}

    def opposing_role(self, row):
        role = STATE if row["actor"] != STATE else (
            DEFENSE if self.charges[row["charge_id"]]["party"] == "defendant_a" else CO_COUNSEL
        )
        return role if role in self.access.active_counsel else DEFENSE

    def response_roles(self, row):
        roles = {self.opposing_role(row)}
        if row["target"] in {"headquarters_stipulation", "shared_client_scope"}:
            roles.update(self.agreement_roles(row))
        return (roles - {row["actor"]}) & self.access.active_counsel

    def record_unused_response(self, role, target, packet, reply):
        row = self.s["motions"].get(target)
        view = packet.get("view", {})
        require(row and row["decision"] is None and role in self.response_roles(row) and
                role not in row["responses"] and role not in row["response_windows"] and
                view.get("role") == role and view.get("stage") == self.sid and
                view.get("motions", {}).get(target) == row and reply.get("action") == "yield_turn",
                "Record only an actual unused response opportunity on the present motion.")
        record = {"motion_id": target, "role_id": role, "input_sha256": digest(packet)}
        row["response_windows"][role] = record
        self.emit("motion_response_opportunity", JUDGE, record)

    def close_unused_election(self, role, target, packet, reply):
        view = packet.get("view", {})
        elections = self.access.state["testimony_elections"]
        require(self.rules["testimony_election_stages"].get(target) == self.sid and target not in elections
                and self.counsel_for_defendant(role, target) and view.get("role") == role
                and view.get("stage") == self.sid and "elect_testimony" in view.get("allowed_actions", [])
                and reply.get("action") == "yield_turn",
                "Use an actual unused election opportunity without attributing assent or waiver.")
        elections[target] = "no_election"
        self.emit("testimony_opportunity_closed", JUDGE,
                  {"role_id": role, "defendant_role": target, "input_sha256": digest(packet)})

    def close_resolved_election(self, target):
        elections = self.access.state["testimony_elections"]
        resolved = [count for count, charge in self.charges.items() if charge["defendant_role"] == target]
        require(self.rules["testimony_election_stages"].get(target) == self.sid and target not in elections
                and resolved and set(resolved) <= self.s["court_orders"].keys(),
                "Resolve this opportunity only after the actual dispositions of this defendant's counts.")
        elections[target] = "no_live_counts"
        self.emit("testimony_opportunity_closed", JUDGE,
                  {"defendant_role": target, "disposition_count_ids": resolved, "election": "no_live_counts"})

    def rule_motion(self, role, target, args):
        row = self.s["motions"].get(target)
        require(row and row["decision"] is None, "Use a pending motion.")
        rule = self.motion_rules[row["target"]]
        expected = FACIAL_RULING if row["stage"] == FACIAL_SUBMISSION else row["stage"]
        require(self.sid == expected and not self.pending(), "Resolve the motion at its current ruling window.")
        decision = args.get("decision")
        require(decision in rule["decisions"], "Use an authorized disposition for this request.")
        self.cite(role, args, rule["requires_read"], rule["legal_ids"])
        opposing_role = self.opposing_role(row)
        require(opposing_role in row["responses"] or opposing_role in row["response_windows"],
                "Receive the affected party's response or verify the actual unused opportunity before ruling.")
        row.update(decision=decision, ruling_reason=args["reason"])
        effect = self.motion_effect(target, row, args)
        return {"motion_id": target, "decision": decision, "charge_id": row["charge_id"],
                "effect": effect, "current_ruling": True}

    def motion_effect(self, identifier, motion, args):
        kind, decision, count = (motion[k] for k in ("target","decision","charge_id"))
        if decision == "deny":
            return {"case_effect": "none"}
        if kind == "facial_pleading" and decision == "grant":
            self.s["court_orders"][count] = {"outcome": "dismissed_pleading", "order_id": identifier, "stage": self.sid}
            return {"dismissed_count_ids": [count], "live_count_ids": self.live_counts()}
        if kind == "facial_pleading":
            return {"scope": "pleading_position_preserved"}
        if kind in {"date_variance","municipal_variance"}:
            value = {"alleged_date": "1924-04-24"} if kind == "date_variance" else {"municipality": "Municipality B"}
            self.s["count_changes"][count] = {**value, "order_id": identifier, "stage": self.sid}
            return {"changed_count_ids": [count], **value}
        if kind in {"refresh_booking_b","refresh_booking_c"}:
            return self.access.authorize(kind, identifier, self._issuer)
        if kind == "shared_client_scope":
            require({DEFENSE,CO_COUNSEL} <= self.access.active_counsel and
                    self.agreement_roles(motion) <= self.declared_assents(motion),
                    "Receive the active defense counsel's express assent before changing their scope.")
            self.access.state["joint_scope"] = True
            return {"joint_advocacy": True, "private_knowledge_shared": False}
        if kind in {"identification_mistrial","late_argument_relief"}:
            return self.remedy_order(identifier, motion, args)
        if kind == "restore_occupation_answer":
            return self.restore_order(identifier, args)
        if kind == "headquarters_stipulation":
            require(self.agreement_roles(motion) <= self.declared_assents(motion),
                    "Record current authorized agreement about the proposed stipulation.")
            return {"scope": "headquarters_identification_only", "case_effect": "limited_stipulation"}
        if kind in {"reported_authority_limit","limit_bank_copy","limit_complaint_use"}:
            facts = args.get("fact_ids", [])
            require(identifiers(facts) and facts and set(facts) <= self.returned() | set(self.rules["exhibit_fact_ids"]),
                    "Identify the particular returned source subject to a use limit.")
            allowed = {
                f for f,v in self.access.facts.items()
                if set(v["doc_ids"]) & set(self.motion_rules[kind]["requires_read"])
            }
            require(set(facts) <= allowed, "Keep the ruling to the motion's authorized source.")
            motion["blocked_facts"] = list(facts)
            return {"merits_use_limited": list(facts)}
        require(False, "No registered effect for this motion.")

    def mark_record(self, role, target, args):
        require(target == self.rules["complaint_document_id"] and self.s["complaint_mark"] is None,
                "Use the authenticated complaint disclosure identifier.")
        self.cite(role, args, ("D031081","D031082"))
        condition = "complaint_marked_and_live_answer_received"
        require(set(self.rules["evidence_foundation"][condition]) <= self.returned(),
                "Return the actual complaint authentication, sworn foundation and live answer before marking the request.")
        key = "MARK-S2"
        self.s["complaint_mark"] = {"mark_id": key, "stage": self.sid, "actor": role, "document_id": target}
        self.access.authorize(condition, key, self._issuer)
        return {"mark_id": key, "document_id": target, "disclosure_effect": "qualified_future_request",
                "admission_effect": "none"}

    def offer_record(self, role, target, args):
        count = self.require_target(role, args)
        require(target == self.rules["complaint_document_id"] and self.s["complaint_mark"] and
                self.access.visible(role, target), "Request and read the marked excerpt first.")
        self.cite(role, args, (target,"D031081","D031082"))
        fact = self.rules["complaint_quote_fact_id"]
        require(args.get("fact_ids") == [fact] and args.get("use") == "impeachment",
                "Offer the actual read wording for its limited purpose.")
        identifier = self.identifier("OF", "offers")
        self.s["offers"][identifier] = {
            "actor": role, "exam_id": None, "witness": None, "fact_ids": [fact],
            "documents": [target], "charge_id": count, "use": "impeachment", "phase": "merits",
            "decision": None, "stage": self.sid, "reason": args["reason"],
        }
        return {"offer_id": identifier, "status": "pending", "mark_id": self.s["complaint_mark"]["mark_id"]}

    def jury_evidence(self):
        blocked = set(self.s["struck_facts"])
        blocked.update(f for row in self.s["motions"].values() for f in row["blocked_facts"]
                       if row["target"] != "limit_complaint_use")
        return [
            {"offer_id": key, "charge_id": row["charge_id"], "use": row["use"],
             "fact": self.access.fact_view(fact), "source_role": row["witness"]}
            for key, row in self.s["offers"].items()
            if row["decision"] == "admitted" and row["use"] in JURY_USES and
            row["charge_id"] in self.live_counts()
            for fact in row["fact_ids"] if fact not in blocked
        ]

    def offer_exam(self, role, args):
        count = self.require_target(role, args)
        exam = self.s["exams"].get(args.get("exam_id"))
        require(exam and exam["stage"] == self.sid and exam["actor"] == role,
                "Use a fresh returned examination from this party and phase.")
        facts = args.get("fact_ids", [])
        use = args.get("use")
        require(identifiers(facts) and facts and set(facts) <= set(exam["fact_ids"])
                and not set(facts) & self.s["struck_facts"].keys(),
                "Offer only the specific unstruck answers actually returned.")
        require(use != "hearing_only" and all(use in self.rules["source_use_facts"][f] for f in facts),
                "Use the authorized purpose for the actual answer.")
        self.cite(role, args, exam["documents"])
        key = self.identifier("OF","offers")
        self.s["offers"][key] = {
            "actor":role,"exam_id":exam["exam_id"],"witness":exam["witness"],"fact_ids":facts,
            "documents":exam["documents"],"charge_id":count,"use":use,"phase":"merits",
            "decision":None,"stage":self.sid,"reason":args["reason"],
        }
        return {"offer_id":key,"status":"pending"}

    def rule_evidence(self, target, args):
        offer = self.s["offers"].get(target)
        decision = args.get("decision")
        require(offer and offer["decision"] is None and decision in {"admitted","excluded"} and not self.pending(),
                "Decide an actual pending offer after objections are settled.")
        blocked = set(self.s["struck_facts"])
        blocked.update(f for row in self.s["motions"].values() for f in row["blocked_facts"]
                       if row["target"] != "limit_complaint_use")
        require(decision == "excluded" or not (blocked & set(offer["fact_ids"])),
                "Apply the existing source-specific scope ruling.")
        offer.update(decision=decision, ruling_reason=args["reason"])
        return {"offer_id":target,"decision":decision,"permitted_use":offer["use"],
                "fact_ids":list(offer["fact_ids"]),"charge_id":offer["charge_id"]}

    def object_to(self, role, target, args):
        count = self.require_target(role, args)
        screens = (("argument",self.s["arguments"]),("offer",self.s["offers"]),("exam",self.s["exams"]))
        kind, row = next(((kind, rows[target]) for kind, rows in screens if target in rows), (None,None))
        late = self.sid == LATE_RELIEF and kind == "argument" and row["stage"] == CLOSING
        require(row and row["actor"] != role and (row["stage"] == self.sid or late),
                "Identify an actual opposing submission in the current objection window.")
        basis = args.get("basis")
        require(basis in self.rules["grounds"], "Use a public objection ground.")
        self.cite(role, args)
        facts = args.get("fact_ids", row.get("fact_ids", []))
        require(identifiers(facts) and set(facts) <= set(row.get("fact_ids", [])),
                "Choose the specific returned portion or challenged offer.")
        if kind != "argument":
            require(facts, "Identify the affected source answers or proffer.")
        key = self.identifier("OB","objections")
        self.s["objections"][key] = {
            "actor":role,"target":target,"target_kind":kind,"fact_ids":facts,"charge_id":count,
            "basis":basis,"reason":args["reason"],"status":"pending","stage":self.sid,
            "documents":args.get("documents",[]),"law_ids":args.get("law_ids",[]),
        }
        return {"objection_id":key,"status":"pending","target":target}

    def rule_objection(self, target, args):
        objection = self.s["objections"].get(target)
        decision = args.get("decision")
        require(objection and objection["status"] == "pending" and decision in {"sustained","overruled"},
                "Use a supported disposition of an actual pending objection.")
        objection.update(status=decision, ruling_reason=args["reason"], effect="none")
        if decision == "sustained":
            identifier = objection["target"]
            if objection["target_kind"] == "argument":
                argument = self.s["arguments"][identifier]
                argument.update(decision="exclude", correction=args["reason"],
                                revision=argument.get("revision",0)+1)
                objection["effect"] = "argument_correction_to_recipients"
            else:
                for fact in objection["fact_ids"]:
                    self.s["struck_facts"][fact] = {"objection_id":target,"stage":self.sid,"target":identifier}
                objection["effect"] = "specific_source_excluded"
            self.s["strikes"].append({"target":identifier,"fact_ids":objection["fact_ids"],
                                      "objection_id":target,"stage":self.sid,"effect":objection["effect"]})
        return {"objection_id":target,"decision":decision,"target":objection["target"],
                "fact_ids":objection["fact_ids"],"effect":objection["effect"]}

    def restore_order(self, identifier, args):
        targets = self.rules["named_source_effects"]["general_occupation_answer"]
        require(args.get("fact_ids") == targets and set(targets) <= self.s["struck_facts"].keys(),
                "Restore only the answer identified by the actual preceding strike.")
        prior = {fact:self.s["struck_facts"].pop(fact) for fact in targets}
        self.s["strikes"].append({"restoration_order":identifier,"stage":self.sid,
                                  "fact_ids":targets,"prior_orders":prior})
        return {"restored_facts":targets,"prior_orders":prior,"current_scope":"restored_answer_only"}

    def jury_arguments(self):
        if not self.s["jury_sworn"]:
            return []
        return [
            {"argument_id":key,"actor":row["actor"],"kind":row["kind"],"charge_id":row["charge_id"],
             "text":row["text"] if row["decision"] == "deliver" else None,
             "correction":row.get("correction"),"revision":row.get("revision",0)}
            for key,row in self.s["arguments"].items() if row["decision"] in {"deliver","exclude"}
        ]

    def argument_packet(self, role, target):
        require(role in self.jurors, "Use the actual juror recipient.")
        argument = next((r for r in self.jury_arguments() if r["argument_id"] == target), None)
        require(argument, "There is no reviewed submission or correction to deliver.")
        return {"role_id":role,"argument_id":target,"argument":argument,"evidence_effect":"none"}

    def receive_argument(self, role, target, args):
        packet = self.argument_packet(role, target)
        value = digest(packet)
        require(args.get("analysis",{}).get("input_sha256") == value,
                "Bind the receipt to the reviewed submission actually received.")
        current = self.s["receipts"].setdefault(target,{})
        require(current.get(role,{}).get("input_sha256") != value, "This recipient already received this version.")
        row = {"input_sha256":value,"input":packet}
        current[role] = row
        self.s["receipt_history"].append({"argument_id":target,"role":role,"stage":self.sid,**row})
        return {"argument_id":target,"input_sha256":value,"revision":packet["argument"]["revision"]}

    def all_arguments_received(self):
        return all(
            self.s["receipts"].get(row["argument_id"],{}).get(role,{}).get("input_sha256")
            == digest(self.argument_packet(role,row["argument_id"]))
            for row in self.jury_arguments() for role in self.jurors
        )

    def issue_directions(self):
        require(all(r["decision"] is not None for r in self.s["instruction_requests"].values()),
                "Resolve the actual instruction applications before issuance.")
        withheld = {r["instruction_id"] for r in self.s["instruction_requests"].values() if r["decision"] == "withdraw"}
        self.s["instructions"] = [
            {"id":rule["id"],"text":rule["text"],
             "charge_ids":[k for k in rule["charge_ids"] if k in self.live_counts()],"legal_ids":rule["legal_ids"]}
            for rule in self.instructions if rule["id"] not in withheld and self.available_instruction(rule)
        ]
        require(self.s["instructions"], "Issue directions for the currently live counts.")
        self.s["issued_revision"] = self.s["instruction_revision"]
        return {"instruction_ids":[r["id"] for r in self.s["instructions"]],"revision":self.s["issued_revision"]}

    def instruction_packet(self, role):
        require(role in self.jurors and self.s["instructions"] and
                self.s["issued_revision"] == self.s["instruction_revision"], "Use the current issued directions.")
        return {"role_id":role,"revision":self.s["issued_revision"],
                "instructions":copy.deepcopy(self.s["instructions"])}

    def receive_instructions(self, role, args):
        packet = self.instruction_packet(role)
        value = digest(packet)
        require(args.get("analysis",{}).get("input_sha256") == value and
                self.s["instruction_receipts"].get(role,{}).get("input_sha256") != value,
                "Bind a new receipt to the actual current directions.")
        self.s["instruction_receipts"][role] = {"input_sha256":value,"input":packet}
        return {"revision":packet["revision"],"input_sha256":value}

    def instructions_received(self):
        return (
            bool(self.s["instructions"]) and self.s["issued_revision"] == self.s["instruction_revision"] and
            all(self.s["instruction_receipts"].get(role,{}).get("input_sha256") == digest(self.instruction_packet(role))
                for role in self.jurors)
        )

    def close_record(self):
        self.ready()
        require(self.sid not in self.s["closures"], "The current evidence snapshot is already bound.")
        presented = {doc for row in self.s["exams"].values() if row["fact_ids"] for doc in row["documents"]}
        if self.sid == STATE_REST:
            require(set(self.rules["state_proof_documents"]) <= presented,
                    "The State-rest record still needs the required authorized sources.")
            for charge in self.live_counts():
                sources = {
                    doc for row in self.s["offers"].values()
                    if row["charge_id"] == charge and row["actor"] == STATE and row["decision"] is not None
                    for doc in row["documents"]
                }
                require(all(alternatives & sources for alternatives in
                            STATE_PRESENTATION[self.charges[charge]["original_count"]]),
                        "Bind an actual State presentation and ruling for the required proof groups on each live count.")
        else:
            require(STATE_REST in self.s["closures"], "Retain the separate State-rest snapshot.")
        body = {"stage":self.sid,"evidence":copy.deepcopy(self.jury_evidence()),
                "count_ids":self.live_counts(),"presented_document_ids":sorted(presented)}
        self.s["closures"][self.sid] = {**body,"sha256":digest(body)}
        return {"stage":self.sid,"sha256":digest(body),"live_count_ids":body["count_ids"]}

    def current_close(self):
        row = self.s["closures"].get(self.sid)
        require(row and digest({k:v for k,v in row.items() if k != "sha256"}) == row["sha256"],
                "Bind the actual immutable record at this hearing.")
        return row

    def move_sufficiency(self, role, args):
        count = self.require_target(role, args)
        require(role != STATE, "A defense motion concerns this client's current count.")
        self.cite(role,args,laws=(self.charges[count]["law"],"L031007"))
        closed = self.current_close()
        require(args.get("analysis",{}).get("record_sha256") == closed["sha256"] and count in closed["count_ids"],
                "Tie the motion to this live count and the current closed record.")
        require(args.get("reason") and not any(x["actor"] == role and x["count"] == count and x["stage"] == self.sid
                                              for x in self.s["sufficiency"].values()),
                "Give a count-specific reason on this record once.")
        key = self.identifier("SU","sufficiency")
        self.s["sufficiency"][key] = {
            "actor":role,"count":count,"stage":self.sid,"record_sha256":closed["sha256"],"decision":None,
            "reason":args["reason"],"documents":args.get("documents",[]),"law_ids":args.get("law_ids",[]),
        }
        return {"motion_id":key,"count_id":count,"record_sha256":closed["sha256"]}

    def rule_sufficiency(self, target, args):
        row = self.s["sufficiency"].get(target)
        decision = args.get("decision")
        closed = self.current_close()
        require(row and row["decision"] is None and row["stage"] == self.sid
                and row["record_sha256"] == closed["sha256"] and decision in {"acquit","deny"},
                "Decide a pending count motion on this actual record.")
        count = row["count"]
        row.update(decision=decision,ruling_reason=args["reason"])
        if decision == "acquit":
            require(count in self.live_counts(), "Use a live count.")
            self.s["court_orders"][count] = {"outcome":"not_guilty","stage":self.sid,"order_id":target,
                                             "record_sha256":closed["sha256"]}
            if not self.live_counts():
                self.start_remedy("all_count_court_judgment", target, closed["sha256"],
                                  "The court resolved the remaining counts on the bound evidence.")
        return {"motion_id":target,"count_id":count,"decision":decision,"record_sha256":closed["sha256"]}

    def start_remedy(self, kind, identifier, record_sha256, notice):
        require(self.stage["round"] == 4 and self.s["termination_pending"] is None,
                "A trial-ending order requires the applicable fourth-round work.")
        self.s["termination_pending"] = {"reason":kind,"stage":self.sid,"order_id":identifier,
                                         "record_sha256":record_sha256,"notice":notice}

    def remedy_order(self, identifier, motion, args):
        require(self.sid in {ID_RELIEF,LATE_RELIEF}, "Use the actual fourth-round remedy window.")
        alternatives = args.get("alternatives", [])
        require(identifiers(alternatives) and alternatives and "limiting_instruction" in alternatives,
                "Record available less extensive remedies and their scope.")
        if motion["decision"] == "grant_limited":
            text = (
                "Assess each identification separately. Use the witness's stated opportunity and uncertainty. "
                "Give no evidentiary weight to the challenged prompt itself."
                if self.sid == ID_RELIEF else
                "Use actual admitted answers and the issued directions. A claim in summation or a premise in a question supplies no evidence."
            )
            self.s["corrections"][identifier] = {"order_id":identifier,"stage":self.sid,"text":text}
            return {"scope":"limited_correction","order_id":identifier,"merits_disposition":False,
                    "recipient_delivery_required":True}
        if self.sid == ID_RELIEF:
            require(self.s["identification_return"] == self.rules["ordered_identification_return"],
                    "Complete the actual identification sequence first.")
            record = {"stage":self.sid,"identification":self.s["identification_return"],
                      "objections":[row for row in self.s["objections"].values()
                                    if row["stage"] == IDENTIFICATION]}
        else:
            require(self.all_arguments_received() and self.instructions_received(),
                    "Bind the actual argument and direction record before later relief.")
            record = {"stage":self.sid,"arguments":self.jury_arguments(),"instructions":self.s["instructions"]}
        self.start_remedy("mistrial_without_merits",identifier,digest(record),
                          "The court ordered a discharge at this hearing. No later merits decision is requested.")
        return {"termination_pending":True,"remedy_record_sha256":digest(record),"alternatives":alternatives}

    def remedy_packet(self, role):
        row = self.s["termination_pending"]
        require(row and role in self.jurors | self.access.active_counsel, "Use an authorized remedy recipient.")
        return {"role_id":role,"stage":row["stage"],"order_id":row["order_id"],
                "notice":row["notice"],"record_sha256":row["record_sha256"]}

    def receive_remedy(self, role, args):
        packet = self.remedy_packet(role)
        current = digest(packet)
        require(role not in self.s["remedy_receipts"] and args.get("analysis",{}).get("input_sha256") == current,
                "Bind the receipt to the actual remedy notice.")
        self.s["remedy_receipts"][role] = {"input_sha256":current,"input":packet}
        return {"order_id":packet["order_id"],"input_sha256":current}

    def correction_packet(self, role, target):
        require(role in self.jurors and target in self.s["corrections"], "Receive an actual issued correction.")
        return {"role_id":role,"correction":copy.deepcopy(self.s["corrections"][target])}

    def receive_correction(self, role, target, args):
        packet = self.correction_packet(role, target)
        expected = digest(packet)
        entries = self.s["correction_receipts"].setdefault(target,{})
        require(role not in entries and args.get("analysis",{}).get("input_sha256") == expected,
                "Bind the actual correction to its recipient.")
        entries[role] = {"input_sha256":expected,"input":packet}
        return {"order_id":target,"input_sha256":expected}

    def corrections_received(self):
        return all(
            self.s["correction_receipts"].get(target,{}).get(role,{}).get("input_sha256") ==
            digest(self.correction_packet(role,target))
            for target in self.s["corrections"] for role in self.jurors
        )

    def complete_remedy(self):
        pending = self.s["termination_pending"]
        require(pending and self.sid == pending["stage"] and not self.s["votes"], "Use the actual pending final order.")
        recipients = self.jurors | self.access.active_counsel
        require(all(self.s["remedy_receipts"].get(role,{}).get("input_sha256") == digest(self.remedy_packet(role))
                    for role in recipients), "Deliver the actual order to the authorized recipients.")
        self.ready()
        self.s["termination"] = {**pending,"recipient_ids":sorted(recipients)}
        self.s["termination_pending"] = None
        if pending["reason"] == "all_count_court_judgment":
            self.s["verdict"] = {key:row["outcome"] for key,row in self.s["court_orders"].items()}
        return copy.deepcopy(self.s["termination"])

    def record_vote(self, session, role, args):
        require(self.instructions_received() and self.all_arguments_received(), "Deliver the current record before a ballot.")
        votes = args.get("votes")
        require(isinstance(votes,dict) and set(votes) == set(self.live_counts()), "Vote only on each current live count.")
        require(all(isinstance(v,dict) and set(v) == {"decision","reason"} and v["decision"] in {"guilty","not_guilty"}
                    and isinstance(v["reason"],str) and v["reason"].strip() for v in votes.values()),
                "Supply a reasoned independent ballot.")
        packet = self.view(session)
        value = digest(packet)
        require(args.get("analysis",{}).get("input_sha256") == value, "Bind the ballot to that juror's actual packet.")
        self.s["votes"][role] = {"ballot":copy.deepcopy(votes),"input":packet,"input_sha256":value}
        return {"ballot_recorded":True,"private":True}

    def finish_verdict(self):
        require(set(self.s["votes"]) == self.jurors and self.instructions_received() and self.all_arguments_received(),
                "Receive each independent current ballot and all required directions.")
        outcomes = {key:row["outcome"] for key,row in self.s["court_orders"].items()}
        for count in self.live_counts():
            votes = {row["ballot"][count]["decision"] for row in self.s["votes"].values()}
            outcomes[count] = next(iter(votes)) if len(votes) == 1 else "hung"
        require(set(outcomes) == set(self.charges), "Record a disposition for every original count.")
        self.s["verdict"] = outcomes
        return dict(outcomes)

    def next_stage(self):
        self.ready()
        require(self.corrections_received(), "Deliver each issued correction before advancing.")
        if self.sid == APPOINTMENT:
            require(self.s["jury_sworn"], "Resolve counsel scope and swear the jury before testimony.")
        if self.sid == APPEARANCE:
            require(self.access.state["counsel_b_present"], "Record the actual separate appearance before proceeding.")
        if self.sid == IDENTIFICATION:
            require(self.s["identification_return"] == self.rules["ordered_identification_return"],
                    "Complete the actual ordered identification exchange.")
        if self.sid in CLOSURES:
            self.current_close()
            require(all(row["decision"] is not None for row in self.s["sufficiency"].values()),
                    "Resolve pending count motions before further proof.")
        if self.stage["kind"] in {"opening","closing"} or self.sid == LATE_RELIEF:
            require(self.all_arguments_received(), "Deliver each actually reviewed submission or correction.")
        if self.sid in {INSTRUCTIONS,LATE_RELIEF}:
            require(self.instructions_received(), "Deliver the current issued directions to the jurors.")
        if self.sid in self.rules["testimony_election_stages"].values():
            eligible = [r for r,sid in self.rules["testimony_election_stages"].items() if sid == self.sid]
            require(all(r in self.access.state["testimony_elections"] for r in eligible),
                    "Obtain the separate actual voluntary election.")
        available_testimony = {doc for doc,row in self.access.docs.items()
                               if row["release_stage_id"] == self.sid and row["roles"]
                               and self.access.visible(JUDGE,doc)}
        presented = {d for exam in self.s["exams"].values() if exam["stage"] == self.sid and exam["fact_ids"]
                     for d in exam["documents"]}
        require(available_testimony <= presented, "Complete the required source work of this stage.")
        release = self.access.advance(self._issuer)
        self.emit("stage_entered","SYSTEM",{"stage_id":self.sid,**release})
        return {"stage_id":self.sid}

    def _act(self, session, role, kind, target, args):
        if kind in {"read_document","read_law","request_discovery"}:
            return self.access.dispatch(session, args)
        if kind == "assign_counsel":
            require(target == DEFENDANT_B and not self.s["temporary_assignment"], "Use the actual limited appointment.")
            self.s["temporary_assignment"] = True
            return {"represented_role":DEFENDANT_B,"temporary":True,"scope":"until_separate_appearance"}
        if kind == "swear_jury":
            require(self.s["temporary_assignment"] and not self.s["jury_sworn"], "Resolve appointment before the oath.")
            require({f"D031{i:03}" for i in range(1,6)} <= set(self.access.state["read"][JUDGE]),
                    "Review the actual certified record before the jury oath.")
            self.s["jury_sworn"] = True
            return {"jury_sworn": True}
        if kind == "record_appearance":
            self.cite(role, args, ("D031016",))
            return self.access.appear(target, self._issuer)
        if kind == "elect_testimony":
            require(target in self.rules["testimony_election_stages"] and
                    self.rules["testimony_election_stages"][target] == self.sid and
                    self.counsel_for_defendant(role, target),
                    "Obtain the separate authorized election at the defendant's own opportunity.")
            return self.access.elect(target,args.get("decision"),self._issuer)
        if kind == "examine":
            return self.examine(role, target, args)
        if kind == "file_motion":
            return self.file_motion(role, target, args)
        if kind == "respond_motion":
            return self.respond_motion(role, target, args)
        if kind == "rule_motion":
            return self.rule_motion(role, target, args)
        if kind == "mark_record":
            return self.mark_record(role, target, args)
        if kind == "offer_record":
            return self.offer_record(role, target, args)
        if kind == "offer_exhibit":
            return self.offer_exam(role, args)
        if kind == "rule_evidence":
            return self.rule_evidence(target, args)
        if kind == "object":
            return self.object_to(role, target, args)
        if kind == "rule_objection":
            return self.rule_objection(target, args)
        if kind == "acknowledge_argument":
            return self.receive_argument(role, target, args)
        if kind == "acknowledge_correction":
            return self.receive_correction(role, target, args)
        if kind == "acknowledge_instructions":
            return self.receive_instructions(role, args)
        if kind == "acknowledge_remedy":
            return self.receive_remedy(role, args)
        if kind == "issue_instructions":
            return self.issue_directions()
        if kind == "close_evidence":
            return self.close_record()
        if kind == "move_sufficiency":
            return self.move_sufficiency(role, args)
        if kind == "rule_sufficiency":
            return self.rule_sufficiency(target, args)
        if kind == "finalize_termination":
            return self.complete_remedy()
        if kind == "vote_counts":
            return self.record_vote(session, role, args)
        if kind == "finalize_verdict":
            return self.finish_verdict()
        if kind == "advance":
            return self.next_stage()
        if kind in {"request_instruction","object_instruction"}:
            require(any(row["id"] == target and self.available_instruction(row) and
                        set(row["charge_ids"]) & set(self.represented_counts(role))
                        for row in self.instructions),
                    "Use a current instruction the evidence and live counts support.")
        if kind in {"opening","closing","prosecution_statement","ask_judge"}:
            self.require_target(role, args)
        return super()._act(session, role, kind, target, args)
