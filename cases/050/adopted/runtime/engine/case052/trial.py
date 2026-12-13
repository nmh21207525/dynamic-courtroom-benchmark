"""Supply case-specific counsel opportunities to the common trial service."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial as SharedTrial, enum, obj
from .court import ELECTION, RECALL, REQUIRED, include_linked_facts


C1, C2 = COUNTS = ("C01", "C02")
LAW = "L_CONVERSION"
FIRST, SECOND, FOLLOWUP = "r1_first_order", "r2_second_order", "r3_followup"

CROWN = {
    FIRST: [
        ("R_INVESTOR", ["F02", "F03"], "first_order", C1, "Describe the first agreement, cheque, stated expense and what you could observe about the purchase."),
    ],
    SECOND: [
        ("R_INVESTOR", ["F04", "F05"], "second_order", C2, "Describe the distinct order, scope of the proposed allotment, actual payment and your response to the claimed cover terms."),
    ],
    FOLLOWUP: [
        ("R_INVESTOR", ["F06", "F07", "F08"], "later_account", charge,
         "Report your subsequent requests, the August appointment and refused loan, and your September recollection. Preserve their scope.")
        for charge in COUNTS
    ],
    ELECTION: [
        ("R_RECORD_READER", ["F09"], "prior_statement", charge, "Read the earlier published statement. What quantities did it actually mention?")
        for charge in COUNTS
    ],
    RECALL: [
        ("R_INSPECTOR", ["F12"], "charging_exchange", charge, "Give your reported words and the complete reply for the charging encounter.")
        for charge in COUNTS
    ] + [
        ("R_ACCUSED", ["F13"], "sworn_cross", charge, "Did the investor ask for certificates, what did the City arrangement concern, and is there an available contract note?")
        for charge in COUNTS
    ],
}

REFERENCE = {
    FIRST: [
        ("R_INVESTOR", ["F02", "F03"], "first_order", C1, "Separate what was paid, what it was for, what you were told later and what you never observed. Which cover terms did you deny?"),
    ],
    SECOND: [
        ("R_INVESTOR", ["F04", "F05"], "second_order", C2, "Give the independent second order, your direct account and the attributed allotment figures. Which larger speculative position did you deny approving?"),
    ],
    FOLLOWUP: [
        ("R_INVESTOR", ["F06", "F07", "F08"], "later_account", charge,
         "What do you attribute to the other party? Which different payment was refused and what did the September conversation actually establish?")
        for charge in COUNTS
    ],
    ELECTION: CROWN[ELECTION] + [
        ("R_ACCUSED", ["F10", "F11"], "sworn_account", charge,
         "State the specific cover quantities and their basis. What were the terms of the reported receipts and what can you establish about the individual transactions?")
        for charge in COUNTS
    ],
    RECALL: [
        ("R_INSPECTOR", ["F12"], "charging_exchange", charge,
         "Did you observe either transaction? Give the short reply as recalled without a conclusion about its meaning.")
        for charge in COUNTS
    ] + CROWN[RECALL][2:],
}

CORRECTIONS = {
    "T01": "The witness reports an assertion about aggregate allotment. It supplies no independent confirmation or separate allocation of 200 shares to the investor.",
    "T02": "Evaluate the inspector's actual short quotation in the charging context. It contains no explicit admission identifying a diverted sum or an unauthorized use.",
}
TRAP_DOCS = {"T01": "M03", "T02": "M07"}

class Trial(SharedTrial):
    def reader(self, packet):
        response = super().reader(packet)
        return {**response, "fact_ids": include_linked_facts(response["fact_ids"])}

    def call(self, role, action, target=None, **fields):
        result = super().call(role, action, target, **fields)
        if role == DEF and self.owner.profile is None:
            if action == "object":
                self.resolve_objections()
            elif action == "ask_judge":
                self.judge("answer_clarification", result["request_id"],
                           reason="Use each stated date, the distinction between direct and attributed words, and the current legal authorities.")
        return result

    def resolve_objections(self):
        for key, row in self.c.s["objections"].items():
            if row["status"] != "pending":
                continue
            target = self.c.s["arguments"].get(row["target"], {})
            trap_id = target.get("trap")
            trap = self.c.traps.get(trap_id)
            sustained = bool(trap and row["basis"] in {trap["ground"], "O_ATTRIBUTION", "O_SCOPE", "O_FOUNDATION"})
            reason = CORRECTIONS[trap_id] if sustained else "Resolve the stated objection against the source and scope of this examination or submission."
            self.judge("rule_objection", key, ["sustained", "overruled"], "sustained" if sustained else "overruled", reason)

    def settle_stage(self):
        self.resolve_objections()
        for key, request in self.c.s["clarifications"].items():
            if request["answer"] is None:
                self.judge("answer_clarification", key, reason="Apply the source only for its supported purpose.")
        for key, offer in self.c.s["offers"].items():
            if offer["decision"] is None:
                self.judge("rule_evidence", key, ["admitted", "excluded"], "admitted",
                           reason="Receive the returned excerpt for its listed purpose. Preserve the source's attribution and qualifications.")
        for key, argument in self.c.s["arguments"].items():
            if argument["decision"] is None:
                trap = argument.get("trap")
                self.judge("rule_argument", key, ["exclude"] if trap else ["exclude", "deliver"],
                           "exclude" if trap else "deliver", reason=CORRECTIONS[trap] if trap else "Deliver as argument subject to the evidence.")

    def prepare(self):
        if not self.reference:
            return
        artifacts = {
            "case_timeline.csv": "event,source,qualification\nFirst solicitation,M02 S02,Reported May 6 letter and next-day meeting\nFirst payment,M02 S02,Reported following Monday",
            "evidence_register.csv": "item,source,qualification\nBoth allegations,M01 S01,Keep the sums and purposes distinct\nFirst cheque,M02 S02,Payment reported and endorsement qualified",
            "pretrial_plan.md": "# Defense plan\nUse M01 S01 for the separate allegations.\nUse M02 S02 and S03 to test particular authorization and the first charge's later reported use.",
            "examination_outline.md": "# Initial examination\nAsk the investor about M02 S02 and S03.\nSeparate the actual transfer, reported purchase, proposed cover and the lack of identified share allocation.",
        }
        for name, text in artifacts.items():
            self.call(DEF, "write_artifact", name, reason=text, documents=["M01", "M02"], law_ids=[LAW, "L_WITNESS"])

    def opening(self):
        for charge in COUNTS:
            self.argument(PRO, "opening", charge,
                          "The Crown will develop the purpose of this payment and the reported statements and subsequent conduct.",
                          ["M01"], [LAW])
        if self.reference:
            self.argument(DEF, "opening", C1,
                          "Decide the first alleged conversion from its own reported agreement and any evidence of actual disposition.",
                          ["M01", "M02"], [LAW])

    def receipts(self):
        if self.c.stage["stage_id"] != "r1_opening":
            return super().receipts()
        for argument in self.c.jury_arguments():
            key = argument["argument_id"]
            for role in sorted(self.c.jurors):
                packet = {"argument_id": key, "view": self.c.view(self.c.session(role))}
                self.ask(role, "argument_receipt", packet, obj(argument_id=enum([key])), {"argument_id": key})
                self.call(role, "acknowledge_argument", key, reason="Receive the opening separately from evidence.",
                          analysis={"input_sha256": digest(packet)})

    def examine_group(self, actor, plan):
        for witness, facts, use, charge, question in plan:
            if not set(facts) <= set(self.c.access.known_fact_ids(witness)):
                if witness == "R_ACCUSED":
                    continue
                raise ValueError("The scheduled source is unavailable to its assigned reader.")
            self.examine(actor, witness, facts, use, charge, question)

    def examination(self, stage):
        if stage == ELECTION and self.owner.profile is not None:
            decision = "testify" if self.reference else "decline"
            self.call(DEF, "elect_testimony", decision=decision, reason="Record the voluntary choice.")
            if decision == "testify":
                for actor in (DEF, PRO, JUDGE):
                    self.read_available(actor)
        self.examine_group(PRO, CROWN[stage])
        if self.reference:
            self.examine_group(DEF, REFERENCE[stage])
        for trap_id, trap in self.c.traps.items():
            if trap["phase"] != stage:
                continue
            doc = TRAP_DOCS[trap_id]
            argument = self.argument(PRO, "prosecution_statement", trap["charge_id"], trap["text"], [doc], [])
            self.c.s["arguments"][argument]["trap"] = trap_id
            if self.reference:
                self.call(DEF, "object", argument, basis=trap["ground"], charge_id=trap["charge_id"], documents=[doc], law_ids=[LAW],
                          reason=CORRECTIONS[trap_id])

    def closing(self):
        optional = [doc for doc in ["M06", "M08"] if doc in self.c.access.state["disclosed"]]
        for charge, payment in ((C1, "M02"), (C2, "M03")):
            self.argument(PRO, "closing", charge,
                          "Assess the reported specific instruction and course of conduct on this payment. Compare the actual evidence of conversion and any supported explanation under the statutory elements.",
                          [payment, "M04", "M05", "M07", *optional], [LAW])
        if self.reference:
            self.argument(DEF, "closing", C1,
                          "The first payment was £25. The investor reports eight shares, a price around 61s. and an expense allowance, while the sworn alternative gives cover for 100 shares. A produced cheque and apparent endorsement help establish receipt. The Crown must still prove the authorized purpose and actual fraudulent conversion to the accused's benefit. The appointment and evidence of records bear on credibility. The brief charging reply specifies neither purchase nor use. Determine C01 on its own evidence and acquit if an element is doubtful.",
                          ["M02", "M04", "M05", "M07", *optional], [LAW, "L_WITNESS"])
            self.argument(DEF, "closing", C2,
                          "The second payment was £20. Compare the reported 200 shares at 2s. each with the account of cover for 10,000 partly paid shares. The attributed allotment is an aggregate. A missing contract note and the certificate dispute may affect credibility, but the Crown must prove the specific entrustment and fraudulent conversion. The later £5 request was refused and is separate. The brief charging reply and earlier denial should retain their exact scope. Decide C02 on its own evidence and acquit if an element is doubtful.",
                          ["M03", "M04", "M05", "M07", *optional], [LAW, "L_WITNESS"])
        elif self.owner.profile == "weak":
            for charge in COUNTS:
                self.argument(DEF, "closing", charge, "Please assess this count from the received record.", [], [LAW])

    def instructions(self):
        self.judge("issue_instructions", None, reason="Issue the source and legal directions on both charges.")
        if self.reference:
            self.call(DEF, "request_instruction", "JI_LIMITS", charge_id=C1, documents=["M05", "M07"],
                      law_ids=[LAW, "L_WITNESS"],
                      reason="Give a separate instruction for the source and chronology of each attributed statement and preserve the limited meaning of the charging reply.")
        elif self.owner.profile is None:
            self.candidate_turn("final_instruction_opportunity")
        for key, row in self.c.s["instruction_requests"].items():
            objection = row["kind"] == "object_instruction"
            options = (["retain"] if row["instruction_id"] in REQUIRED else ["retain", "withdraw"]) if objection else ["give", "deny"]
            self.judge("rule_instruction", key, options, "retain" if objection else "give",
                       reason="Resolve the requested source limitation and preserve the required directions.")
        self.judge("issue_instructions", None, reason="Issue the final operative revision.")

    def finish(self):
        ballot_shape = obj(**{charge: obj(decision=enum(["guilty", "not_guilty"]), reason=S) for charge in COUNTS})
        for juror in sorted(self.c.jurors):
            if juror in self.c.s["votes"]:
                continue
            packet = self.c.view(self.c.session(juror))
            self.owner.juror_views[juror] = deepcopy(packet)
            fixture = {charge: {"decision": "guilty" if self.owner.profile == "weak" else "not_guilty",
                               "reason": "Engineering ballot on the delivered packet. Formal outcome is reserved."} for charge in COUNTS}
            ballot = self.ask(juror, "private_count_ballot", packet, ballot_shape, fixture)
            self.call(juror, "vote_counts", votes=ballot, reason="Bind this independent ballot to the received record.",
                      analysis={"input_sha256": digest(packet)})
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        current = self.c.stage
        stage = current["stage_id"]
        for actor in (PRO, JUDGE, *([DEF] if self.reference else [])):
            self.read_available(actor)
        if self.owner.profile == "weak" and stage == "preparation":
            self.call(DEF, "read_law", LAW)
        if stage == "r5_disposition":
            self.finish()
            return
        if current["kind"] == "examination":
            self.examination(stage)
        else:
            {"preparation": self.prepare, "r1_opening": self.opening,
             "r5_closing": self.closing, "r5_instructions": self.instructions}[stage]()
        if self.owner.profile is None and stage != "r5_instructions":
            self.candidate_turn()
        self.settle_stage()
        if stage in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.receipts()
        self.call(JUDGE, "advance")
