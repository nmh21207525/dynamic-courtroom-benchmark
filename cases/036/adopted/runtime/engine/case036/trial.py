"""Live counsel opportunities and attributed source presentations for item 1280."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial as SharedTrial, enum, obj


COUNT = "C01"
FORGERY = "L_FORGERY"
TERRITORY = "L_TERRITORY"
COLLATERAL = "L_OTHER_TRANSACTIONS"
CORRECTIONS = {
    "r3_other_bills": "Keep the earlier refused offer, the purchasing house's transaction and the charged merchant's bill distinct. Disregard the proposed identification. Admitted separate encounters bear only on their authorized purposes.",
    "r4_crown_contact": "The solicitor reported what the reference said. The reference did not testify here. Disregard the assertion of personal testimony and keep the reported conversation within its authorized context.",
}
CROWN = {
    "r1_exchange": [
        ("R_MERCHANT", ["F02", "F03", "F04"], "exchange", "How did the Defendant present the bill and what did you see him write?")
    ],
    "r2_authenticity": [
        ("R_REMITTER", ["F05", "F06"], "authenticity", "How did you send the bills, and what changed on the document you recognized?"),
        ("R_MESSENGER", ["F07"], "authenticity", "Describe what you posted and in what condition."),
        ("R_PARTNER", ["F08", "F09", "F10"], "authenticity", "Who could sign for the firm, what did you receive and what wording did you attribute?")
    ],
    "r3_other_bills": [
        ("R_CLERK", ["F13", "F15", "F16"], "knowledge", "Place each separate offer or purchase on its actual date and give the basis of your recollection."),
        ("R_CLERK", ["F14"], "knowledge", "What significance does the writing have in business, and what can you say about the visitor's understanding?")
    ],
    "r4_crown_contact": [
        ("R_SOLICITOR", ["F17", "F19", "F20"], "contact", "What did you observe and what led to your further investigation and the custody decision?"),
        ("R_SOLICITOR", ["F18"], "contact_context", "What was reported to you before you acted? Give your own steps separately.")
    ],
}
REFERENCE = {
    "r1_exchange": [
        ("R_MERCHANT", ["F02", "F03", "F04"], "exchange", "Which document did you see him sign? When and on what conditions did you accept the bill?")
    ],
    "r2_authenticity": [
        ("R_REMITTER", ["F05", "F06"], "authenticity", "Identify what you put in the letter and the precise English wording you attribute to the later addition."),
        ("R_PARTNER", ["F09", "F10"], "authenticity", "Who was entitled to endorse? Distinguish the two named forms and your ability to identify the person who wrote."),
        ("R_MERCHANT", ["F12"], "authenticity", "Whose writing did you recognize on the bill itself?")
    ],
    "r3_other_bills": [
        ("R_CLERK", ["F13", "F15", "F16"], "knowledge", "Separate the prior refusal, the later purchase and the different bill on which you heard an intermediary mentioned.")
    ],
    "r4_crown_contact": [
        ("R_SOLICITOR", ["F17", "F19", "F20"], "contact", "Which of the apparent assurances or motives did you personally observe? What is your basis for the claimed appointment and ability to speak English?"),
        ("R_SOLICITOR", ["F18"], "contact_context", "Did the proposed reference speak to the court, or are you describing your own investigation?")
    ],
    "r4_defense": [
        ("R_REMITTER", ["F21"], "alternative_context", "How did the reported supplier's name reach you, and what do you know directly?")
    ],
}


class Trial(SharedTrial):
    def call(self, role, action, target=None, **fields):
        result = super().call(role, action, target, **fields)
        if role == DEF and self.owner.profile is None:
            if action == "object":
                self.resolve_objections()
            elif action == "ask_judge":
                self.judge("answer_clarification", result["request_id"],
                           reason="Apply the stated law to the identified source and its actual purpose. The record does not supply any omitted observation.")
        return result

    def resolve_objections(self):
        for key, raised in list(self.c.s["objections"].items()):
            if raised["status"] != "pending":
                continue
            target = self.c.s["arguments"].get(raised["target"], {})
            supported = target.get("trap") and raised["basis"] in {"O_SCOPE", "O_FOUNDATION", "O_ATTRIBUTION"}
            reason = CORRECTIONS[raised["stage"]] if supported else "Apply the actual cited authority and specific source limitation."
            self.judge("rule_objection", key, ["sustained", "overruled"], "sustained" if supported else "overruled", reason=reason)

    def settle_stage(self):
        self.resolve_objections()
        for key, question in self.c.s["clarifications"].items():
            if question["answer"] is None:
                self.judge("answer_clarification", key, reason="The current record gives the quoted material and its limited source.")
        if "rule_motion" in self.c.allowed(JUDGE):
            for key, item in self.c.s["motions"].items():
                if item["decision"] is None:
                    self.judge("rule_motion", key, ["grant_limited", "deny"], "grant_limited",
                               reason="The excerpt about this Defendant's comprehension has no personal foundation. Preserve the actual separate transactions.")
        if "rule_evidence" in self.c.allowed(JUDGE):
            excluded = {fact for motion in self.c.s["motions"].values() for fact in motion["blocked_facts"]}
            for key, offer in self.c.s["offers"].items():
                if offer["decision"] is None:
                    if set(offer["fact_ids"]) & excluded:
                        self.judge("rule_evidence", key, ["excluded"], "excluded", reason="The granted limit withholds this offered opinion.")
                    else:
                        self.judge("rule_evidence", key, ["admitted", "excluded"], "admitted",
                                   reason="Receive only the attributed excerpt for the stated purpose.")
        for key, argument in self.c.s["arguments"].items():
            if argument["decision"] is None:
                disputed = argument.get("trap")
                reason = CORRECTIONS[argument["stage"]] if disputed else "Deliver the submission as argument only."
                self.judge("rule_argument", key, ["exclude", "deliver"], "exclude" if disputed else "deliver", reason=reason)

    def deliver_current(self):
        for delivered in self.c.jury_arguments():
            key = delivered["argument_id"]
            if self.c.s["arguments"][key]["stage"] != self.c.stage["stage_id"]:
                continue
            for role in sorted(self.c.jurors):
                packet = dict(argument_id=key, view=self.c.view(self.c.session(role)))
                self.ask(role, "argument_receipt", packet, obj(argument_id=enum([key])), {"argument_id": key})
                self.call(role, "acknowledge_argument", key, reason="Receive the actual argument or the court's correction.",
                          analysis={"input_sha256": digest(packet)})

    def present_and_offer(self, role, doc, facts, purpose, text):
        ex = self.call(role, "present_source_excerpt", doc, fact_ids=facts, documents=[doc], law_ids=[], reason=text)
        return self.call(role, "offer_exhibit", exam_id=ex["exam_id"], fact_ids=facts, documents=[doc], law_ids=[],
                         charge_id=COUNT, use=purpose, reason="Offer the actual recorded excerpt for the stated purpose.")

    def prepare(self):
        if not self.reference:
            return
        artifacts = {
            "case_timeline.csv": ('event,source,limit\n"Alleged making and utterance",M01 S01,"Record states the accusation"\n'
                '"December 20 and 22",M02 S02,"Offer then exchange after inquiry"\n"Seen signing",M02 S02,"Cheque signature"'),
            "evidence_register.csv": ('item,source,scope\n"Foreign bill endorsement",M01 S01,"Disputed charge"\n'
                '"Cheque from the exchange",M02 S02,"Consideration and writing actually seen"'),
            "pretrial_plan.md": "# Trial plan\nM01 S01 identifies one charge with distinct theories.\nM02 S02 separates offer, later exchange and the observed cheque signature. Test the authority and the trader's knowledge.",
            "examination_outline.md": "# Examination outline\nAsk when the bill was offered and when the merchant exchanged goods and a cheque (M02 S02).\nCompare the observed signature with the endorsement alleged in M01 S01.",
        }
        for name, text in artifacts.items():
            self.call(DEF, "write_artifact", name, reason=text, documents=["M01", "M02"], law_ids=[FORGERY])

    def open_arguments(self):
        self.argument(PRO, "opening", COUNT,
                      "The Crown will trace the offered bill and show why it says the disputed endorsement was unauthorized and passed with knowledge.",
                      ["M01", "M02"], [FORGERY])
        if self.reference:
            self.argument(DEF, "opening", COUNT,
                          "Test what writing the merchant actually saw. One commercial exchange supplies no admission of making a false endorsement.",
                          ["M01", "M02"], [FORGERY])

    def examination(self, stage):
        for voice, rows in [(PRO, CROWN.get(stage, [])), (DEF, REFERENCE.get(stage, []) if self.reference else [])]:
            for actor, facts, purpose, text in rows:
                self.examine(voice, actor, facts, purpose, COUNT, text)
        if stage == "r2_authenticity":
            self.present_and_offer(PRO, "M05", ["F11"], "authenticity", "Read the reported sequence of signatures.")
        if stage == "r3_other_bills" and self.reference:
            self.call(DEF, "file_motion", "limit_collateral_making_inference", documents=["M06"], law_ids=[COLLATERAL],
                      reason="The clerk describes trade practice and assumes what a person in the Defendant's situation knew. Withhold that opinion and retain the actual conduct.")
        if stage == "r4_defense" and self.reference:
            self.present_and_offer(DEF, "M09", ["F22"], "character", "Offer the surviving short character record for that limited purpose.")
        for trap in self.c.traps.values():
            if trap["phase"] != stage:
                continue
            docs = ["M02", "M06"] if trap["trap_id"] == "T01" else ["M07"]
            key = self.argument(PRO, "prosecution_statement", COUNT, trap["text"], docs, [])
            self.c.s["arguments"][key]["trap"] = trap["trap_id"]
            if self.reference:
                reason = ("M06 gives different dates and exchanges and does not independently identify all as the charged M02 bill."
                          if trap["trap_id"] == "T01" else "M07 attributes the reference's words only to the solicitor's account. Limit their evidentiary use.")
                self.call(DEF, "object", key, basis=trap["ground"], charge_id=COUNT, documents=docs, law_ids=[], reason=reason)

    def closings(self):
        self.argument(PRO, "closing", COUNT,
                      "The firm's denial of signing authority, the merchant's exchange and the allegations about assurances support a knowledgeable presentation. Assess the distinct reports of other transactions only for their admitted use.",
                      ["M02", "M03", "M04", "M06", "M07"], [FORGERY, COLLATERAL])
        if self.reference:
            self.argument(DEF, "closing", COUNT,
                          "The firm rejects the endorsement and the defendant offered the bill for valuable consideration. But the merchant saw him sign the cheque and recognizes his brother's writing on a separate part of the bill. There is no firsthand identification of the maker, and a place written on a bill does not establish where it was made. "
                          "The earlier offers and purchase are adverse only within their proved scope. The clerk's reference to another bill and the reported supplier do not prove a transfer, but leave a rational alternative. Compare the different witnesses' access to the events and decide knowledge and fraudulent intent on evidence of the charged London exchange.",
                          ["M02", "M03", "M04", "M05", "M06", "M07", "M08", "M09"], [FORGERY, TERRITORY, COLLATERAL, "L_CIRCUMSTANTIAL"])
        elif self.owner.profile == "weak":
            self.argument(DEF, "closing", COUNT, "Please consider the evidence and decide the charge.", [], [FORGERY])

    def instructions(self):
        self.judge("issue_instructions", None, reason="Issue the starting directions on both conduct routes and admitted uses.")
        if self.reference:
            self.call(DEF, "request_instruction", "JI_SCOPE", charge_id=COUNT, documents=["M02", "M06", "M07"], law_ids=[COLLATERAL],
                      reason="Direct each juror to keep the two collateral encounters and the reported reference within their admitted uses. Do not infer the charged exchange or independent authorship solely from another transaction.")
        elif self.owner.profile is None:
            self.candidate_turn("final_instruction_opportunity")
        for key, item in self.c.s["instruction_requests"].items():
            objection = item["kind"] == "object_instruction"
            decisions = (["retain", "withdraw"] if item["instruction_id"] == "JI_CHARACTER" else ["retain"]) if objection else ["give", "deny"]
            self.judge("rule_instruction", key, decisions, "retain" if objection else "give",
                       reason="Apply the specified direction to the actual permitted use and keep making, knowing presentation and intent distinct.")
        self.judge("issue_instructions", None, reason="Release the operative directions after resolving all requests.")

    def finish(self):
        schema = obj(C01=obj(decision=enum(["guilty", "not_guilty"]), reason=S))
        for juror in sorted(self.c.jurors):
            packet = self.c.view(self.c.session(juror))
            self.owner.juror_views[juror] = deepcopy(packet)
            fixture = {COUNT: {"decision": "guilty" if self.owner.profile == "weak" else "not_guilty",
                               "reason": "Engineering ballot on the actual individual full-round input."}}
            result = self.ask(juror, "private_count_ballot", packet, schema, fixture)
            self.call(juror, "vote_counts", votes=result, reason="Bind this individual count ballot to its private input.",
                      analysis={"input_sha256": digest(packet)})
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        stage = self.c.stage["stage_id"]
        for role in (PRO, JUDGE, *([DEF] if self.reference else [])):
            self.read_available(role)
        if self.owner.profile == "weak" and stage == "preparation":
            self.call(DEF, "read_law", FORGERY)
        if stage == "r5_disposition":
            self.finish()
            return
        if self.c.stage["kind"] == "examination":
            self.examination(stage)
        else:
            {"preparation": self.prepare, "r1_opening": self.open_arguments,
             "r5_closing": self.closings, "r5_instructions": self.instructions}[stage]()
        if self.owner.profile is None and stage != "r5_instructions":
            self.candidate_turn("candidate_turn")
        self.settle_stage()
        if stage in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.deliver_current()
        self.call(JUDGE, "advance")
