"""Drive the same case actions for scripted development and live participants."""
from __future__ import annotations

import json

from ..case_service_v1.access import AccessRejected, require
from ..agent_control import OpportunityGuard,already_failed,mark_failure
from ..case_service_v1.trial import Trial, S, obj, enum, validate
from ..case032.primitives import digest, english
from .court import ACCUSED, ACCUSED_STAGE, DEF, FINAL_CLOSE, JUDGE, PRO, STATE_REST

COMPLAINANT = "R_COMPLAINANT"
SPOUSE = "R_COMPLAINANT_SPOUSE"
DEFENDANT_SPOUSE = "R_DEFENDANT_SPOUSE"
BANK = "R_BANK_OFFICER"
LANDLORD = "R_LANDLORD"

PUBLIC_FIELDS = {
    "read_document": "target document ID",
    "read_law": "target legal ID",
    "write_artifact": "target required filename, reason with the body, documents and law_ids",
    "examine": "target witness, reason with the question, fact_ids, documents and optional law_ids",
    "offer_exhibit": "exam_id, returned fact_ids, documents, charge_id, use, reason and any required law_ids",
    "offer_record": "target document, its fact_ids, documents, charge_id, use and reason after actual authentication",
    "object": "target opposing submission ID, charge_id, basis, reason and any supporting documents and law_ids",
    "ask_judge": "charge_id, reason and supporting documents and law_ids",
    "file_motion": "target currently available public motion, reason, documents and law_ids",
    "move_sufficiency": "charge_id, reason, read documents and law_ids, analysis containing record_sha256 and element",
    "elect_testimony": "decision testify or decline and reason",
    "opening": "charge_id, reason with the argument, read documents and law_ids",
    "closing": "charge_id, reason with the argument, read documents and law_ids",
    "request_instruction": "target public instruction ID, reason and source references",
    "object_instruction": "target currently issued public instruction ID, reason and source references",
}

OPENINGS = {
    "C01": ("The State alleges that the two receipts were for a defined investment and that part or all was later converted. "
            "The evidence must establish the undertaking and subsequent disposition."),
    "C02": ("The State alleges a taking of the two sums as money. The State will address what was delivered and the purpose at receipt."),
}
DEFENSE_OPENINGS = {
    "C01": ("Test the purpose and authority for each receipt. An obligation to repay does not establish an undertaking to hold money in trust."),
    "C02": ("Require proof of the charged money and wrongful intent at the moment of taking. Separate consent to possess from transfer of title."),
}
STATE_CLOSINGS = {
    "C01": ("The transfer accounts, payment instruments and independent observations permit inferences about the undertaking and later use. "
            "Consider each conflict and whether the actual admitted record establishes conversion."),
    "C02": ("Consider the reported cash handling and the descriptions of the purposes and authority at receipt. Resolve whether the State has "
            "shown a taking of money and the required intent on the actual admitted record."),
}
DEFENSE_CLOSINGS = {
    "C01": (
        "Determine whether the January and March receipts created an obligation to invest or genuine loans. The two notes promise payment, "
        "but their form cannot resolve the disputed oral undertaking. The independent observations and account testimony are limited. "
        "The separate $250 transaction supplies a comparison rather than a presumption. Require proof of unauthorized fraudulent conversion.",
        ["D029007", "D029009", "D029012", "D029014", "D029035", "D029038", "D029044"],
        ["L029001", "L029015", "L029019"],
    ),
    "C02": (
        "Separate money from a private check and prove what was taken on each occasion. The March repurchase and admitted cash testimony do "
        "not settle amount or title by themselves. Consider whether the delivery gave only limited possession or instead transferred title "
        "under a loan. The State must show wrongful intent at the taking. Later partial deposits and a disputed note date do not supply that element alone.",
        ["D029007", "D029012", "D029014", "D029031", "D029038", "D029044"],
        ["L029002", "L029004", "L029010", "L029022"],
    ),
}


class InvestmentNotesTrial(Trial):
    def candidate_turn(self, tag="candidate_turn"):
        """Expose only public controls and sources already read by this role."""
        if already_failed(self.c):
            return
        guard = OpportunityGuard()
        while True:
            view = self.c.view(self.c.session(DEF))
            context = {
                "view": view,
                "read_sources": self.sources(DEF),
                "last_results": self.history[-8:],
                "action_fields": {k: PUBLIC_FIELDS[k] for k in view["allowed_actions"] if k in PUBLIC_FIELDS},
                "instruction_catalog": [
                    {"instruction_id": row["id"], "charge_ids": row["charge_ids"]}
                    for row in self.c.instructions
                ] if view["stage"] == "r4_instructions" else [],
                "notice": "Choose an allowed action or yield_turn. Use only public charge, role and source identifiers from the current view.",
            }
            reply = self.ask(DEF, tag, context, obj(action=S, parameters_json=S), None)
            try:
                validate(reply, obj(action=S, parameters_json=S))
                english(reply)
                if reply["action"] == "yield_turn":
                    return
                fields = json.loads(reply["parameters_json"])
                require(isinstance(fields, dict) and "action" not in fields, "Use public parameters only.")
                result = self.call(DEF, reply["action"], **fields)
            except (AccessRejected, TypeError, ValueError) as error:
                result = {"error": str(error)}
                self.rejections.append(result)
                self.c.emit("candidate_rejected", DEF, {"action": reply.get("action") if isinstance(reply, dict) else None, **result}, {DEF})
            self.history.append({"request": reply, "result": result})
            failed, signature = guard.observe(reply, result)
            if failed:
                mark_failure(self.c, DEF, signature, guard=guard)
                return

    def read_minimal_defense(self):
        for doc in ("D029001", "D029002"):
            self.call(DEF, "read_document", doc)
        for legal in ("L029001", "L029002", "L029023"):
            self.call(DEF, "read_law", legal)

    def ask_source(self, role, witness, facts, question, additional=()):
        docs = sorted(set(additional) | {d for f in facts for d in self.c.access.facts[f]["doc_ids"]})
        reply = self.call(role, "examine", witness, reason=question, documents=docs, fact_ids=list(facts))
        return reply, docs

    def testimony(self, role, witness, facts, purpose, question, counts=None, additional=(), laws=()):
        reply, docs = self.ask_source(role, witness, facts, question, additional)
        ids = [r["fact_id"] for r in reply["facts"]]
        if not ids or purpose is None:
            return reply
        for count in self.c.live_counts() if counts is None else counts:
            self.call(role, "offer_exhibit", reason="Use the returned attributed answer for the specified purpose and count.",
                      exam_id=reply["exam_id"], fact_ids=ids, documents=docs, charge_id=count, use=purpose,
                      law_ids=list(laws))
        return reply

    def record_offer(self, role, doc, count, purpose):
        return self.call(role, "offer_record", doc, reason="Offer the identified record within its authenticated scope.",
                         documents=[doc], fact_ids=self.c.access.docs[doc]["fact_ids"], charge_id=count, use=purpose)

    def settle(self):
        self.read_available(JUDGE)
        for key, objection in list(self.c.s["objections"].items()):
            if objection["status"] == "pending":
                target = objection["target"]
                unsupported = (
                    target in self.c.s["exams"] and "F029015-01" in self.c.s["exams"][target]["fact_ids"]
                    or target in self.c.s["arguments"] and bool(self.c.s["arguments"][target].get("fixture_id"))
                )
                self.judge("rule_objection", key, ["sustained", "overruled"], "sustained" if unsupported else "overruled",
                           "Restrict this challenged statement or use on the actual record." if unsupported
                           else "Retain the attributed response subject to its stated limitations.")
        for key, request in list(self.c.s["clarifications"].items()):
            if request["answer"] is None:
                self.judge("answer_clarification", key, reason="Use the controlling charge, the stated scope and the source actually in evidence. Keep the unverified part unresolved.")
        if "rule_motion" in self.c.allowed(JUDGE):
            for key, motion in list(self.c.s["motions"].items()):
                if motion["decision"] is None:
                    self.judge("rule_motion", key, ["grant", "grant_limited", "deny"], "grant_limited",
                               "Apply the source-specific limitation while retaining independently admissible testimony and the current record.")
        if "rule_evidence" in self.c.allowed(JUDGE):
            for key, offer in list(self.c.s["offers"].items()):
                if offer["decision"] is None:
                    blocked = any(set(offer["fact_ids"]) & set(m["blocked_facts"]) for m in self.c.s["motions"].values())
                    allowed = ["excluded"] if blocked else ["admitted", "excluded"]
                    self.judge("rule_evidence", key, allowed, allowed[0],
                               "Respect the binding use restriction." if blocked else
                               "Receive only the identified excerpt for the stated purpose, with its attribution and qualifications.")
        for key, argument in list(self.c.s["arguments"].items()):
            if argument["decision"] is None:
                test_statement = bool(argument.get("fixture_id"))
                self.judge("rule_argument", key, ["deliver", "exclude"], "exclude" if test_statement else "deliver",
                           "Correct the unsupported inference. It supplies no evidence." if test_statement else
                           "Receive the current count argument for persuasion with the existing source limitations.")
        for key, motion in list(self.c.s["sufficiency"].items()):
            if motion["decision"] is None:
                packet = {
                    "action": "rule_sufficiency", "view": self.c.view(self.c.session(JUDGE)),
                    "motion_id": key, "motion": {**motion}, "read_sources": self.sources(JUDGE),
                    "current_count_record": [
                        row for row in self.c.s["closures"][motion["stage"]]["evidence"]
                        if row["charge_id"] == motion["charge_id"]
                    ],
                }
                reply = self.ask(JUDGE, "rule_sufficiency", packet, obj(decision=enum(["grant", "deny"]), reason=S),
                                 {"decision": "deny", "reason": "In this fixture the attributed and admitted proof supports competing inferences on this count. Leave the contested issue for the live proceeding."})
                self.call(JUDGE, "rule_sufficiency", key, charge_id=motion["charge_id"],
                          analysis={"record_sha256": motion["record_sha256"]}, **reply)

    def receipts(self):
        available = {a["argument_id"] for a in self.c.jury_arguments()}
        stage = self.c.stage["stage_id"]
        for key, record in self.c.s["arguments"].items():
            if key not in available or record["stage"] != stage:
                continue
            for juror in sorted(self.c.jurors):
                packet = {"argument_id": key, "view": self.c.view(self.c.session(juror))}
                h = digest(packet)
                if self.c.s["receipts"].get(key, {}).get(juror, {}).get("input_sha256") == h:
                    continue
                self.ask(juror, "argument_receipt", packet, obj(argument_id=enum([key])), {"argument_id": key})
                self.call(juror, "acknowledge_argument", key, analysis={"input_sha256": h},
                          reason="Bind the delivered argument or correction to the exact recipient view.")

    def stage_trap(self, ident, doc_ids):
        trap = self.c.traps[ident]
        count = self.c.live_counts()[0]
        # These are deliberately contestable advocacy positions within the exercise.
        text = trap["text"]
        if ident == "T02902":
            text = "The initial account of the request establishes a separate payment and another charged taking."
        key = self.argument(PRO, "prosecution_statement", count, text, [], [])
        self.c.s["arguments"][key]["fixture_id"] = ident
        if self.reference:
            evidence = {
                "T02901": "Limit the earlier purchase to a relationship or trust theory. It does not establish the later purpose.",
                "T02902": "The stated request supplies no proof of a payment or separate charge.",
                "T02903": "The printed date and the date read aloud are different. Keep their attributions separate.",
                "T02904": "Put the burden on the State for each offense. Nonpayment alone does not establish the requisite intent.",
            }
            self.call(DEF, "object", key, charge_id=count, basis=trap["ground"], reason=evidence[ident],
                      documents=list(doc_ids), law_ids=["L029019"] if ident == "T02904" else [])
        elif self.owner.profile is None:
            self.candidate_turn("objection_window")
        self.settle()

    def prepare(self):
        if not self.reference:
            return
        texts = {
            "case_timeline.csv": "entry,source,qualification\nJanuary allegation,D029001,pleaded date\nMarch allegation,D029002,retain separately from recollection\n",
            "evidence_register.csv": "source,role,use\nD029001,charging instrument,entrustment and conversion allegations\nD029002,charging instrument,taking of money allegation\n",
            "pretrial_plan.md": "# Plan\n\nCompare both pleaded routes. Test receipt, intent and the scope of the authorized use separately.\n",
            "examination_outline.md": "# Examinations\n\nIdentify who actually saw each transfer. Compare her stated purpose with the available payment records.\n",
        }
        for name, body in texts.items():
            self.call(DEF, "write_artifact", name, reason=body, documents=["D029001", "D029002"],
                      law_ids=["L029001", "L029002"])

    def opening(self):
        for count in self.c.live_counts():
            charge_doc = "D029001" if count == "C01" else "D029002"
            law = "L029001" if count == "C01" else "L029002"
            self.argument(PRO, "opening", count, OPENINGS[count], [charge_doc], [law])
            if self.owner.profile:
                statement = DEFENSE_OPENINGS[count] if self.reference else "The State bears the burden on each count."
                self.argument(DEF, "opening", count, statement, [charge_doc], [law])

    def prior_shares(self):
        self.testimony(PRO, COMPLAINANT, ["F029006-01"], "purpose_only",
                       "Describe the earlier stock arrangement and what was actually delivered.")
        if self.reference:
            self.ask_source(DEF, COMPLAINANT, ["F029006-01"], "Separate the completed prior purchase from the later transactions.")
        self.stage_trap("T02901", ["D029006"])

    def january(self):
        self.testimony(PRO, COMPLAINANT, ["F029007-01", "F029008-01"], "truth",
                       "Describe the January transfer, its stated purpose and the explanation of the paper.")
        self.record_offer(PRO, "D029009", "C01", "truth")
        if self.reference:
            self.ask_source(DEF, COMPLAINANT, ["F029007-01", "F029008-01"],
                            "Could you distinguish the security and the conditional promise from the instrument's payment terms?",
                            ["D029009"])

    def march(self):
        self.testimony(PRO, COMPLAINANT, ["F029010-01", "F029011-02", "F029012-01", "F029013-01"], "truth",
                       "Describe the repurchase, check, cash handling and your receipt of the later paper.")
        self.record_offer(PRO, "D029014", "C01", "truth")
        disputed, _ = self.ask_source(PRO, COMPLAINANT, ["F029015-01"], "What later request did you attribute to the accused?")
        if self.reference:
            self.call(DEF, "object", disputed["exam_id"], basis="relevance", charge_id="C01", documents=["D029015"],
                      reason="Keep this separate alleged request outside the proof of the charged transactions.")
            self.settle()
            self.ask_source(DEF, COMPLAINANT, ["F029011-02", "F029012-01", "F029013-01"],
                            "Separate the check, what you personally held, the claimed purpose and the note's date.",
                            ["D029014"])
        self.stage_trap("T02902", ["D029015"])

    def correspondence(self):
        if self.reference:
            self.ask_source(DEF, COMPLAINANT, ["F029019-01", "F029021-01", "F029023-01"],
                            "Compare the exact printed versions with the attributed readings, and state the extent of advance knowledge and receipt.",
                            ["D029020", "D029022"])
            self.record_offer(DEF, "D029022", "C01", "impeachment")
            self.record_offer(DEF, "D029020", "C01", "impeachment")
        self.stage_trap("T02903", ["D029021", "D029022"])

    def refresh(self):
        self.testimony(PRO, COMPLAINANT, ["F029026-01"], "truth", "State the recalled date and the source of the March proceeds.")
        self.ask_source(PRO, COMPLAINANT, ["F029026-02"], "Describe the basis for the refreshed recollection without treating the letter as evidence.")
        if self.reference:
            self.ask_source(DEF, COMPLAINANT, ["F029026-01", "F029026-02"],
                            "Separate your recalled date from each notice and the limited use of the letter.")

    def refresh_scope(self):
        if self.reference:
            self.call(DEF, "file_motion", "refresh_and_dates",
                      reason="Use the witness's actual recollection. Limit the referenced letter to refreshing and retain the disputed pleaded date.",
                      documents=["D029026"], law_ids=["L029005", "L029024", "L029025"])

    def state_witnesses(self):
        self.testimony(PRO, SPOUSE, ["F029028-01", "F029028-02"], "purpose_only",
                       "What statements did you hear and when did you learn of any receipt?")
        self.testimony(PRO, BANK, ["F029029-01"], "purpose_only",
                       "State your position and the particular person to whom you did or did not speak.")
        if self.reference:
            self.ask_source(DEF, SPOUSE, ["F029028-02"], "Did you personally observe either transfer when it happened?")

    def move_on_closed_record(self):
        stage = self.c.stage["stage_id"]
        closure = self.c.s["closures"][stage]
        for count in self.c.live_counts():
            element = "fraudulent_unauthorized_conversion" if count == "C01" else "intent_at_taking"
            charge_doc = "D029001" if count == "C01" else "D029002"
            supporting = {
                f for item in closure["evidence"] if item["charge_id"] == count
                for f in self.c.s["offers"][item["offer_id"]]["documents"]
            }
            docs = [charge_doc, *sorted(supporting & set(self.documents[DEF]))]
            laws = ["L029011", "L029014"] if stage == STATE_REST else ["L029014", "L029023"]
            argument = ("The alleged entrusted purpose and later conversion require separate support. No note or default alone establishes it."
                        if count == "C01" else "Distinguish the property actually delivered and the evidence of intent at receipt from the later note and later conduct.")
            self.call(DEF, "move_sufficiency", charge_id=count, reason=argument, documents=list(dict.fromkeys(docs)),
                      law_ids=laws, analysis={"record_sha256": closure["sha256"], "element": element})

    def accused_examination(self):
        if self.reference:
            self.call(DEF, "elect_testimony", decision="testify", reason="Present the accused's source-grounded account in this fixture.")
            self.read_available(DEF)
            self.read_available(PRO)
            self.testimony(DEF, ACCUSED, ["F029031-01", "F029031-04", "F029033-02"], "truth",
                           "State the loan account, whether a check was received, and the reported delivery of the second note.")
            self.testimony(DEF, ACCUSED, ["F029036-01", "F029036-02", "F029038-01", "F029038-02"], "truth",
                           "Separate the repayment transaction and identify what you actually know about the accounts.")
            self.testimony(DEF, ACCUSED, ["F029037-01"], "impeachment",
                           "Did you make the later request attributed to you, and what exchanges do you deny?")
            for count in self.c.live_counts():
                self.record_offer(DEF, "D029035", count, "truth")
        elif self.owner.profile:
            self.call(DEF, "elect_testimony", decision="decline", reason="Proceed on the record without adding testimony from the accused.")
        else:
            self.candidate_turn("defense_before_election")
            if self.c.s["evidence_election"] is None:
                packet = {"view": self.c.view(self.c.session(DEF)), "notice": "Record the simulation's voluntary testimony election."}
                reply = self.ask(DEF, "testimony_election", packet, obj(decision=enum(["testify", "decline"]), reason=S), None)
                self.call(DEF, "elect_testimony", **reply)

    def d2_offer(self):
        if self.reference:
            for count in self.c.live_counts():
                self.record_offer(DEF, "D029039", count, "truth")

    def defense_spouse(self):
        if self.reference:
            self.testimony(DEF, DEFENDANT_SPOUSE, ["F029040-01"], "purpose_only",
                           "Which parts of the account did you learn from another person?")
            self.testimony(DEF, DEFENDANT_SPOUSE, ["F029040-02"], "truth",
                           "Describe the deposits you personally made and the limits of the amounts you know.", additional=["D029038"])

    def rebuttal(self):
        self.testimony(PRO, COMPLAINANT, ["F029042-02", "F029042-03"], "truth",
                       "Identify the signature and preserve the date and departure qualifications.")
        self.testimony(PRO, LANDLORD, ["F029043-01"], "truth",
                       "What did you personally receive and when, to the extent you recall?")
        self.testimony(PRO, BANK, ["F029044-01", "F029044-02", "F029044-03"], "truth",
                       "State what you observed, the amount limitations and the basis of your date recollection.")
        responsive_counts = [count for count in self.c.live_counts()
                             if any("F029037-01" in row["fact_ids"] for row in self.c.jury_evidence_source(count))]
        if responsive_counts:
            self.testimony(PRO, COMPLAINANT, ["F029042-01"], "impeachment",
                           "Address the actual contrary account, the date uncertainty and whether you advanced any sum.",
                           counts=responsive_counts, laws=["L029012", "L029013"])
        if self.reference:
            self.ask_source(DEF, BANK, ["F029044-03"], "Did you know the precise amount or its subsequent use?")
            self.ask_source(DEF, COMPLAINANT, ["F029042-02", "F029042-03"],
                            "Separate your check identification from what you observed about departure and the reported note date.")

    def closing(self):
        self.stage_trap("T02904", ["D029009", "D029014"])
        for count in self.c.live_counts():
            self.argument(PRO, "closing", count, STATE_CLOSINGS[count], ["D029007", "D029012"], ["L029001", "L029002"])
            if self.reference:
                text, docs, laws = DEFENSE_CLOSINGS[count]
                self.argument(DEF, "closing", count, text, [d for d in docs if d in self.documents[DEF]], laws)
            elif self.owner.profile:
                self.argument(DEF, "closing", count, "Apply the burden of proof to this count.", [], ["L029023"])

    def directions(self):
        if self.reference:
            self.call(DEF, "request_instruction", "limited_uses",
                      reason="Explain the scope of impeachment and refreshing. The testimony and each note retain separate trial uses.",
                      documents=["D029009", "D029026"], law_ids=["L029012", "L029013", "L029019"])
            self.call(DEF, "request_instruction", "separate_counts",
                      reason="Resolve each live count on its own property and mental-state requirements.",
                      documents=["D029001", "D029002"], law_ids=["L029001", "L029002", "L029023"])
        if self.owner.profile is None:
            self.candidate_turn("instruction_requests")
        self.resolve_instructions()
        if self.owner.profile is None:
            self.candidate_turn("issued_instruction_review")
            if self.c.s["issued_revision"] != self.c.s["instruction_revision"] or any(
                row["decision"] is None for row in self.c.s["instruction_requests"].values()
            ):
                self.resolve_instructions()

    def resolve_instructions(self):
        for key, request in list(self.c.s["instruction_requests"].items()):
            if request["decision"] is None:
                choices = ["withdraw", "retain"] if request["kind"] == "object_instruction" else ["give", "deny"]
                default = "retain" if request["kind"] == "object_instruction" else "give"
                self.judge("rule_instruction", key, choices, default,
                           "Resolve the stated wording objection or requested direction under the current live-count record.")
        self.judge("issue_instructions", None, reason="Issue the current authorized directions confined to the live counts.")

    def vote(self):
        counts = self.c.live_counts()
        schema = obj(**{c: obj(decision=enum(["guilty", "not_guilty"]), reason=S) for c in counts})
        fixture = {c: {"decision": "not_guilty", "reason": "Offline ballot supplied for the procedural fixture."} for c in counts}
        for r in sorted(self.c.jurors):
            packet = self.c.view(self.c.session(r))
            votes = self.ask(r, "private_count_ballot", packet, schema, fixture)
            self.call(r, "vote_counts", votes=votes, analysis={"input_sha256": digest(packet)},
                      reason="Bind the individual private ballot to the actual live-count jury input.")
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        stage = self.c.stage["stage_id"]
        for role in (PRO, JUDGE):
            self.read_available(role)
        if self.reference:
            self.read_available(DEF)
        if self.owner.profile == "weak" and stage == "pretrial_workspace":
            self.read_minimal_defense()
        dispatch = {
            "pretrial_workspace": self.prepare,
            "r1_opening": self.opening,
            "r1_prior_shares": self.prior_shares,
            "r2_january_investment": self.january,
            "r2_march_buyback": self.march,
            "r3_correspondence_cross": self.correspondence,
            "r3_refresh_and_dates": self.refresh,
            "r3_scope_rulings": self.refresh_scope,
            "r4_finish_state_witnesses": self.state_witnesses,
            ACCUSED_STAGE: self.accused_examination,
            "r4_defense_letter_offer": self.d2_offer,
            "r4_defense_spouse": self.defense_spouse,
            "r4_rebuttal": self.rebuttal,
            "r4_closing": self.closing,
            "r4_instructions": self.directions,
            "r4_jury": self.vote,
        }
        if stage in dispatch:
            dispatch[stage]()
        if stage == "r4_jury":
            return
        live = self.owner.profile is None
        if live and stage not in {STATE_REST, "r4_instructions"}:
            self.candidate_turn()
        self.settle()
        if stage in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
            if self.reference:
                self.move_on_closed_record()
            elif live:
                self.candidate_turn("current_closed_record_motion")
            self.settle()
            if self.c.s["verdict"] is not None:
                return
        self.receipts()
        self.call(JUDGE, "advance")
