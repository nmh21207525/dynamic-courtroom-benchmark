"""Supply case-specific counsel opportunities to the common trial service."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial as SharedTrial, enum, obj
from .court import AUTHORITY, REQUIRED, include_linked_facts


CHARGE = "C01"
LAW = "L_PRETENCE"
SUBSCRIPTIONS = "r2_other_subscriptions"
INQUIRY = "r3_investigator"
PREMISES = "r4_premises_and_missions"

CROWN = {
    "r1_subscription": [
        ("R_SUBSCRIBER", ["F03", "F04", "F05", "F06"], "charged_reliance", "Give the words you heard, the payment and your reason for making it. Describe the receipt and what happened later."),
    ],
    SUBSCRIPTIONS: [
        ("R_FIRST_CLERK", ["F07", "F08"], "separate_payment", "Describe the payment and the timing of your own receipt."),
        ("R_SECOND_CLERK", ["F09"], "separate_payment", "Give the organization name you heard and the amount, handwriting and receipt timing."),
        ("R_PARTNER", ["F10", "F11", "F12"], "separate_payment", "Distinguish payment through the clerk, book entries and the approach about a new charity."),
    ],
    INQUIRY: [
        ("R_OFFICER", ["F13", "F14"], "arrest_and_attribution", "Report the actual exchange, what you saw on the receipt, and what information you got elsewhere."),
        ("R_OFFICER", ["F15", "F16", "F17", "F18", "F19"], "prior_account_foundation", "Explain when you gave each earlier account and distinguish the questions put from the words you personally recall."),
    ],
    PREMISES: [
        ("R_DOCK_CLERK", ["F20", "F21", "F22"], "premises_observation", "Give your own office knowledge and explain what you personally observed or could not exclude."),
        ("R_OTHER_SECRETARY", ["F23", "F24"], "organizational_inference", "Give your means of learning of organizations and accurately describe the conduct you saw."),
        ("R_FIRST_MISSIONARY", ["F25", "F26", "F27", "F28"], "organizational_inference", "Explain your regular work, the groups you heard of and the limits of your contacts."),
        ("R_SECOND_MISSIONARY", ["F29", "F30"], "organizational_inference", "Explain what you said about cessation and your basis for it."),
    ],
    AUTHORITY: [
        ("R_TREASURER", ["F31", "F32", "F33"], "office_and_authority", "State your role and its end, what you knew of the accused and the source of the reported renaming."),
        ("R_FORMER_SECRETARY", ["F34"], "office_and_authority", "Describe your inquiry and the claimed vice-president's statements. Distinguish the reply from what you heard and identify the limits of the date and authority evidence."),
    ],
}

REFERENCE = {
    "r1_subscription": [
        ("R_SUBSCRIBER", ["F03", "F04", "F05"], "charged_reliance", "What words did you hear in February? When did you see the dated receipt and did you pay the second time? What first made you believe the accused represented this organization?"),
    ],
    SUBSCRIPTIONS: [
        ("R_FIRST_CLERK", ["F07"], "separate_payment", "Whose payment was this, and was the receipt before or after it?"),
        ("R_SECOND_CLERK", ["F09"], "separate_payment", "What date, sum and name are shown by your own testimony? What can you say about what the charged payer saw?"),
        ("R_PARTNER", ["F11", "F12"], "separate_payment", "Which reported approach was about a new charity? What is your source for each older payment?"),
    ],
    INQUIRY: [
        ("R_OFFICER", ["F13", "F14"], "arrest_and_attribution", "Did you know of cessation yourself or from someone else? Which spelling did you see and what was the attributed explanation?"),
        ("R_OFFICER", ["F15", "F16", "F18"], "prior_account_foundation", "Distinguish the alleged offer from the different words suggested in cross. What did you omit first, and on which hearing was the request for summary treatment made?"),
    ],
    PREMISES: [
        ("R_DOCK_CLERK", ["F20", "F22"], "premises_observation", "Was your denial limited to the firm's own premises? What correspondence is uncertain and what could you see from the distance described?"),
        ("R_OTHER_SECRETARY", ["F23", "F24"], "organizational_inference", "Which publications did you expect to see, and what individual conduct did you actually observe on board?"),
        ("R_FIRST_MISSIONARY", ["F25", "F26"], "organizational_inference", "Which body did you hear about and what would your regular contacts have revealed?"),
        ("R_SECOND_MISSIONARY", ["F29", "F30"], "organizational_inference", "Which part comes from your own daily contact, and which part from a meeting you did not attend?"),
    ],
    AUTHORITY: [
        ("R_TREASURER", ["F31", "F32", "F33"], "office_and_authority", "When did your tenure end? Identify precisely how you came to hear of a name change and what you personally knew about an appointment."),
        ("R_FORMER_SECRETARY", ["F34"], "office_and_authority", "Explain the sequence of your reply and the personal meeting, whose words you heard, and any distinction between a later confirmation and authority at the charged payment."),
    ],
}

CORRECTIONS = {
    "T01": "The separate handwritten receipt is for the other payer. Consider it only within its comparative source limits. Decide the transfer alleged in C01 from the charged transaction.",
    "T02": "The investigator reports receiving information on cessation and did not give his whole account at the first examination. Keep firsthand testimony, attributed information and the timing of earlier statements distinct.",
}
TRAP_DOCS = {"T01": "M04", "T02": "M06"}


class Trial(SharedTrial):
    def reader(self, packet):
        result = super().reader(packet)
        return {**result, "fact_ids": include_linked_facts(result["fact_ids"])}

    def call(self, role, action, target=None, **fields):
        result = super().call(role, action, target, **fields)
        if role == DEF and self.owner.profile is None:
            if action == "object":
                self.resolve_objections()
            elif action == "ask_judge":
                self.judge("answer_clarification", result["request_id"],
                           reason="Distinguish the charged and separate payments, the attributed words and what each witness observed. Use the current record and operative legal rule.")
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
            "case_timeline.csv": "event,source,qualification\nCharged solicitation,M02 S03,Reported February date and separate later request\nProduced receipt,M02 S03,Earlier date on paper than reported paid episode",
            "evidence_register.csv": "item,source,qualification\nCharging line,M01 S01,Five shillings alleged\nCharged subscriber account,M02 S03,Ten shillings reported and receipt was not contemporaneous",
            "pretrial_plan.md": "# Defense plan\nM01 S01 supplies the charged amount.\nM02 S03 gives the claimed words and payment. Test the actual inducement before evaluating any later claim or possible collection authority.",
            "examination_outline.md": "# Initial examination\nUse M02 S03 to test the February request and the date on the receipt.\nUse M02 S04 to separate the later meeting and any other charitable group.",
        }
        for name, text in artifacts.items():
            self.call(DEF, "write_artifact", name, reason=text, documents=["M01", "M02"], law_ids=[LAW, "L_MONEY"])

    def opening(self):
        self.argument(PRO, "opening", CHARGE, "The Crown will present the subscriber's payment, his understanding and the evidence of the represented collection authority.",
                      ["M01", "M02"], [LAW])
        if self.reference:
            self.argument(DEF, "opening", CHARGE, "Keep the charged transaction separate from any later request. The words, receipt timing and basis for believing the accused was authorized need separate examination.",
                          ["M01", "M02"], [LAW, "L_MONEY"])
 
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

    def examination(self, stage):
        for actor, plan in ((PRO, CROWN[stage]), (DEF, REFERENCE[stage] if self.reference else [])):
            for witness, facts, use, question in plan:
                self.examine(actor, witness, facts, use, CHARGE, question)
        for trap_id, trap in self.c.traps.items():
            if trap["phase"] != stage:
                continue
            doc = TRAP_DOCS[trap_id]
            argument = self.argument(PRO, "prosecution_statement", CHARGE, trap["text"], [doc], [])
            self.c.s["arguments"][argument]["trap"] = trap_id
            if self.reference:
                self.call(DEF, "object", argument, basis=trap["ground"], charge_id=CHARGE, documents=[doc], law_ids=["L_MONEY"],
                          reason=CORRECTIONS[trap_id])

    def closing(self):
        self.argument(PRO, "closing", CHARGE,
                      "Consider the recurring charged subscription and the subscriber's reason for paying. Weigh the later receipt accounts, the stated locations, the investigator's account and the limitations of the claimed authority when you decide what was represented.",
                      ["M02", "M03", "M04", "M06", "M08", "M11", "M12"], [LAW, "L_CONTEXT", "L_MONEY"])
        if self.reference:
            self.argument(DEF, "closing", CHARGE,
                          "The charged subscriber gives the short subscription request and says he paid ten shillings because he believed the accused was the collector. The charging line says five and the receipt bears an earlier date. "
                          "The later handwritten five-shilling receipt involves another firm. The rule on the description of money does not replace proof of the transaction. "
                          "The officer's information about cessation came from others. He did not state it all at the first examination. The office denial is limited to certain premises; the reported cessation meeting was not attended by the witness who cited it. "
                          "The former treasurer gives a reported change of name. The former secretary says he personally heard the claimed vice-president confirm the authority, but does not establish its effective date. Weigh this, the competing accounts and the claimed offer. The Crown must prove what was false when the money was obtained and the requisite intent. If it has not done so beyond reasonable doubt, return not guilty.",
                          ["M02", "M04", "M06", "M07", "M08", "M10", "M11", "M12"], [LAW, "L_CONTEXT", "L_MONEY"])
        elif self.owner.profile == "weak":
            self.argument(DEF, "closing", CHARGE, "Please assess the evidence on C01.", [], [LAW])

    def instructions(self):
        self.judge("issue_instructions", None, reason="Issue the source and legal directions on the single charge.")
        if self.reference:
            self.call(DEF, "request_instruction", "JI_MONEY", charge_id=CHARGE, documents=["M02", "M04", "M12"],
                      law_ids=["L_MONEY", LAW],
                      reason="Keep the charged transfer, distinct five-shilling receipt, and alleged false pretence separate when applying the description rule.")
        elif self.owner.profile is None:
            self.candidate_turn("final_instruction_opportunity")
        for key, row in self.c.s["instruction_requests"].items():
            objection = row["kind"] == "object_instruction"
            options = (["retain"] if row["instruction_id"] in REQUIRED else ["retain", "withdraw"]) if objection else ["give", "deny"]
            self.judge("rule_instruction", key, options, "retain" if objection else "give",
                       reason="Resolve the requested source limitation and preserve the required directions.")
        self.judge("issue_instructions", None, reason="Issue the final operative revision.")

    def finish(self):
        ballot_shape = obj(C01=obj(decision=enum(["guilty", "not_guilty"]), reason=S))
        for juror in sorted(self.c.jurors):
            if juror in self.c.s["votes"]:
                continue
            packet = self.c.view(self.c.session(juror))
            self.owner.juror_views[juror] = deepcopy(packet)
            fixture = {"C01": {"decision": "guilty" if self.owner.profile == "weak" else "not_guilty",
                               "reason": "Engineering ballot on the delivered packet. Formal outcome is reserved."}}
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
