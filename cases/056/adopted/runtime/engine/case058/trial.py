"""Sequence the published witness opportunities and actual callback receipts."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.access import require
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial as SharedTrial, enum, obj
from .evidence_receipts import reader_packet


COUNTS = ("C01", "C02")
CORRECTION = ("Disregard the unsupported suggestion of firsthand observation. "
              "The constable described his inquiries and attributed replies.")
PRESENTATION = {
    "r1_authority": [(PRO, "R_DRAWER", ("F03", "F04", "F05"), "reported_account", COUNTS)],
    "r2_presentation": [(PRO, "R_PAYEE", ("F06", "F07"), "reported_account", ("C02",)),
                        (PRO, "R_SHOPKEEPER", ("F08", "F09"), "reported_account", ("C02",))],
    "r3_bank": [(PRO, "R_HEAD_BANK", ("F10",), "reported_account", COUNTS),
                (PRO, "R_BRANCH_MANAGER", ("F11", "F12"), "reported_account", COUNTS),
                (PRO, "R_CONSTABLE", ("F13",), "reported_account", COUNTS),
                (PRO, "R_CONSTABLE", ("F14",), "notice_only", ("C02",))],
    "r4_defense": [(JUDGE, "R_ACCUSED", ("F16", "F17", "F18"), "reported_account", COUNTS),
                   (JUDGE, "R_MESSENGER", ("F19",), "reported_account", ("C01",)),
                   (JUDGE, "R_SCRIBE", ("F20",), "reported_account", COUNTS)],
    "r5_recall": [(JUDGE, "R_PAYEE", ("F22",), "reported_account", COUNTS)],
}
QUESTIONS = {
    "r1_authority": [("R_DRAWER", ["F03", "F04"], "State what you recognize and how sure you are about the handwriting."),
                     ("R_DRAWER", ["F05"], "Describe earlier dealings and any actual permission.")],
    "r2_presentation": [("R_PAYEE", ["F06", "F07"], "Separate what you were given, what you did and the times you report."),
                        ("R_SHOPKEEPER", ["F08", "F09"], "Identify the receipt, payment and timing you personally know.")],
    "r4_defense": [("R_MESSENGER", ["F19"], "Confine the answer to what happened when you went to the bank."),
                   ("R_SCRIBE", ["F20"], "Distinguish the order and the separate note, and state what you did not hear or see.")],
    "r5_recall": [("R_PAYEE", ["F22"], "Identify what you can still establish about that specification and showing it.")],
}
CLOSINGS = {
    "C01": ("The scribe directly attributes the writing of the body and the signing to different actors. The drawer denied permission, "
            "and the rent arrangement and earlier own cheques do not extend it to this order. Set that adverse evidence against the work "
            "context described on recall. The specification is unlocated and the payee says it was not shown. The stamped note supports "
            "a discussion of work only within its reported terms. Test separately whether the false making had the specific intent to defraud."),
    "C02": ("The payee reports an earlier loan, a handover and a belief the order was good. The shopkeeper received it through another person, "
            "saw the endorsement later and estimates a different first-visit time. Those facts support investigation of knowing presentation, "
            "but leave room for independent action by the payee. Cooke treats conditional presentation as capable of uttering when the actor knowingly "
            "presents it as genuine. The separate note and the recall bear on the claimed work purpose without making the bill and specification the same paper. "
            "Resolve the accused's act, knowledge and intent separately."),
}
CLOSING_DOCS = {
    "C01": ["M02", "M06", "M10", "M11", "M12"],
    "C02": ["M03", "M04", "M06", "M11", "M12"],
}


class Trial(SharedTrial):
    def reader(self, packet):
        return super().reader(reader_packet(packet,self.c.rules["continuation_groups"]))

    def judge(self, action, target, choices=None, decision=None, reason="Apply the source and purpose assigned to this proceeding."):
        if action == "rule_argument" and self.c.s["arguments"][target].get("trap"):
            choices, decision, reason = ["exclude"], "exclude", CORRECTION
        if action == "rule_objection":
            objection = self.c.s["objections"][target]
            offer = self.c.s["offers"].get(objection["target"])
            if offer and "F14" in offer["fact_ids"]:
                reason = ("The reply is attributed and is excluded from this merits record." if decision == "sustained"
                          else "The inquiry account can be received solely for what was reported to the constable.")
            if self.c.s["arguments"].get(objection["target"], {}).get("trap"):
                reason = CORRECTION
        if action == "rule_evidence" and "F14" in self.c.s["offers"][target]["fact_ids"]:
            reason = "Resolve the offer within its stated inquiry-only use. It supplies no proof that a reply is true."
        if action == "rule_instruction" and self.c.s["instruction_requests"][target]["kind"] == "object_instruction":
            choices, decision = ["retain"], "retain"
        return super().judge(action, target, choices, decision, reason)

    def receipts(self):
        stage = self.c.stage["stage_id"]
        for argument in self.c.jury_arguments():
            key = argument["argument_id"]
            if self.c.s["arguments"][key]["stage"] != stage:
                continue
            for juror in sorted(self.c.jurors):
                packet = dict(argument_id=key, view=self.c.view(self.c.session(juror)))
                self.ask(juror, "argument_receipt", packet, obj(argument_id=enum([key])), dict(argument_id=key))
                self.call(juror, "acknowledge_argument", key, reason="Receive the reviewed argument or correction.",
                          analysis=dict(input_sha256=digest(packet)))

    def election(self):
        view = self.c.view(self.c.session("R_ACCUSED"))
        packet = dict(role_id="R_ACCUSED", stage=view["stage"], choices=["testify", "decline"],
                      notice="This is your own voluntary election. Return only the choice. No adverse inference follows a decline.")
        reply = self.ask("R_ACCUSED", "voluntary_election", packet, obj(decision=enum(packet["choices"])),
                         dict(decision="testify" if self.reference else "decline"))
        self.c.authorized_election = reply["decision"]
        try:
            self.call(DEF, "elect_testimony", decision=reply["decision"],
                      reason="Record the accused's confirmed voluntary choice.")
        finally:
            self.c.authorized_election = None

    def present(self, stage):
        for actor, witness, facts, use, charges in PRESENTATION.get(stage, []):
            if witness == "R_ACCUSED" and not self.c.s["defendant_elected"]:
                continue
            charge, *other_charges = charges
            first = self.examine(actor, witness, list(facts), use, charge,
                                 "Read the assigned passage and keep its observations, attribution and qualifications.")
            if first:
                offer = self.c.s["offers"][first]
                for other in other_charges:
                    self.call(actor, "offer_exhibit", exam_id=offer["exam_id"], fact_ids=offer["fact_ids"],
                              documents=offer["documents"], charge_id=other, use=use,
                              reason="Tender the same returned passage on this separately assigned count.")
            if facts != ("F14",):
                self.settle()

    def reference_questions(self, stage):
        for witness, facts, question in QUESTIONS.get(stage, []):
            docs = sorted({key for fact in facts for key in self.c.access.facts[fact]["doc_ids"]})
            self.call(DEF, "examine", witness, fact_ids=facts, documents=docs, law_ids=[], reason=question)

    def issue_challenge(self):
        trap, = self.c.traps.values()
        key = self.argument(PRO, "prosecution_statement", "C02", trap["text"], ["M08"], [])
        self.c.s["arguments"][key]["trap"] = True
        if self.reference:
            offers = [name for name, offer in self.c.s["offers"].items() if "F14" in offer["fact_ids"]]
            if offers:
                self.call(DEF, "object", offers[0], basis="O_SOURCE_SCOPE", charge_id="C02", documents=["M08"],
                          reason="The constable recounts other people's replies. Exclude them or confine their use to his inquiries.")

    def submissions(self, kind):
        for count in COUNTS:
            if kind == "opening":
                self.argument(PRO, "opening", count, "The Crown will present the reported evidence on the order and the alleged act.",
                              ["M01", "M02"], ["L_ORDER"])
                if self.reference:
                    self.argument(DEF, "opening", count, "Test the authority and the act charged through separately attributed evidence.",
                                  ["M01", "M02"], ["L_ORDER"])
            else:
                laws = ["L_ORDER"] if count == "C01" else ["L_ORDER", "L_CONDITIONAL"]
                recall = any(entry["charge_id"] == count and entry["fact"]["fact_id"] == "F22" for entry in self.c.jury_evidence())
                docs = [doc for doc in CLOSING_DOCS[count] if doc != "M12" or recall]
                self.argument(PRO, "closing", count, "The Crown asks you to apply the charged elements to the evidence actually admitted.",
                              docs, laws)
                if self.owner.profile is not None:
                    answer = CLOSINGS[count] if recall else (
                        "Use the properly admitted account of writing, signing and the separate note. "
                        "Decide the alleged act and intent on this count under the proof actually received.")
                    self.argument(DEF, "closing", count, answer if self.reference else "Consider the evidence for this count.",
                                  docs if self.reference else [], laws if self.reference else [])

    def directions(self):
        for key, row in self.c.s["instruction_requests"].items():
            if row["decision"] is not None:
                continue
            if row["kind"] == "object_instruction":
                self.judge("rule_instruction", key, ["retain"], "retain")
            else:
                self.judge("rule_instruction", key, ["give", "deny"], "give")
        self.judge("issue_instructions", None, reason="Issue the current directions on the distinct counts and the permitted uses.")

    def ballots(self):
        schema = obj(**{count: obj(decision=enum(["guilty", "not_guilty"]), reason=S) for count in COUNTS})
        for role in sorted(self.c.jurors):
            packet = self.c.view(self.c.session(role))
            self.owner.juror_views[role] = deepcopy(packet)
            fixture = {count: dict(decision="not_guilty" if self.reference else "guilty",
                                   reason="Offline engineering fixture choice on the separately assigned count.") for count in COUNTS}
            votes = self.ask(role, "private_count_ballot", packet, schema, fixture)
            self.call(role, "vote_counts", reason="Record a private reasoned ballot on each separate count.",
                      votes=votes, analysis=dict(input_sha256=digest(packet)))
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        stage, kind = self.c.stage["stage_id"], self.c.stage["kind"]
        for role in [PRO, JUDGE] + ([DEF] if self.reference else []):
            self.read_available(role)
        if kind == "jury":
            self.ballots()
            return
        if kind in {"opening", "closing"}:
            self.submissions(kind)
        if kind == "election":
            self.election()
        self.present(stage)
        if self.reference:
            self.reference_questions(stage)
        if stage == "r3_bank":
            self.issue_challenge()
        if self.owner.profile is None:
            self.candidate_turn("objection_window" if stage == "r3_bank" else "candidate_turn")
        self.settle()
        if kind == "instructions":
            self.directions()
        self.receipts()
        if stage in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.call(JUDGE, "advance")
