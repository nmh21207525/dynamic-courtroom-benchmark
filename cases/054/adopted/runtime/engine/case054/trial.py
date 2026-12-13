"""Actual source-reader, candidate, court and juror opportunities."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial as SharedTrial, enum, obj
from .court import END, INQUIRY, MAIN, MERITS, OTHER, PRIOR, PRIOR_DOC, REQUIRED_DIRECTIONS


EXAMINATIONS = {
    "r1_exchange": [
        ("R_SHOPKEEPER", 3, 5, "charged_exchange", MAIN, "Read the reported tender, the transfer, identification and qualifications about each person."),
        ("R_MESSENGER", 6, 6, "charged_exchange", OTHER, "Distinguish the messenger's observation of both people and her ability to identify the note."),
        ("R_BOXKEEPER", 7, 7, "charged_exchange", MAIN, "Read the account of change and what the cashbox contained."),
        ("R_INNKEEPER", 8, 9, "charged_exchange", MAIN, "Read the onward transfer and key and annotation evidence."),
        ("R_COLLECTOR", 10, 10, "charged_exchange", MAIN, "Identify the reported outgoing payment and limits of identification."),
        ("R_INSPECTOR", 11, 11, "charged_opinion", MAIN, "Give the actual opinion on the first produced note."),
    ],
    "r2_comparators": [
        ("R_EARLY_GROCER", 12, 13, "other_transaction", MAIN, "Read the June 2 handling and recognition limits."),
        ("R_BOOT_MANAGER", 14, 14, "other_transaction", MAIN, "Read the June 7 identification, inscription and later handling."),
        ("R_BOOTMAKER", 15, 16, "other_transaction", MAIN, "Read the June 9 exchange and comparative identification limits."),
        ("R_LINEN", 17, 18, "other_transaction", MAIN, "Read the June 13 note, roll and change account."),
        ("R_TAILOR", 19, 20, "other_transaction", MAIN, "Read the June 30 tender, return and source for recognition."),
        ("R_TAILOR_PARTNER", 21, 21, "other_transaction", MAIN, "Read the annotation and handling of the June 30 note."),
        ("R_MORNING_CLERK", 22, 23, "other_transaction", OTHER, "Distinguish the morning participants and the reported time gap."),
        ("R_MORNING_PARENT", 24, 25, "other_transaction", OTHER, "Read what the senior clerk observed about each person and the note."),
        ("R_SHOP_CASHIER", 26, 26, "other_transaction", MAIN, "Read whether another same-denomination note was taken and the deposit route."),
        ("R_COURIER", 27, 27, "other_transaction", MAIN, "Read the precise source and transfer of the remittance."),
        ("R_BANKER", 28, 28, "other_transaction", MAIN, "Identify the morning note through the bank entry and the note presented."),
    ],
    "r3_evening": [
        ("R_EVENING_CLERK", 29, 31, "evening_circumstances", MAIN, "Read the later note appearance, the exchange and what was within earshot."),
        ("R_EVENING_CLERK", 35, 35, "evening_circumstances", OTHER, "Identify which objects the evening clerk described as produced."),
        ("R_BOY", 32, 32, "evening_circumstances", OTHER, "Distinguish seeing the handoff from identifying what passed."),
        ("R_FIRST_CONSTABLE", 33, 34, "evening_circumstances", OTHER, "Read the stated association, name and investigation with its limitations."),
        ("R_SECOND_CONSTABLE", 36, 37, "evening_circumstances", MAIN, "Read the actual observations, words and results of the pocketbook search."),
    ],
    "r4_comparison": [
        ("R_INSPECTOR", 38, 42, "comparison_opinion", MAIN, "Read the number and scope of the produced specimens, the signature and date qualifications, and the basis of the conclusion."),
    ],
}

CLOSING_DOCS = ["M02", "M03", "M05", "M08", "M09", "M10", "M11", "M12", "M13"]
CLOSING_LAWS = ["L_UTTER", "L_PARTY", "L_OTHER", "L_PLATE", "L_LATER"]
REFERENCE_CLOSING = (
    "The July 4 morning bank entry matches a produced note. The evening grocery note was never identified among the seven produced notes. "
    "The assistant saw a handoff without seeing the object. The reported remark and claimed destruction can support an inference, "
    "and the later encounter and arrest must be weighed with the clerk's account, the empty pocketbook and the accused's claimed gold sale. "
    "Whiley permits a fair inference about knowledge at the charged June 28 tender. The later evening exchange may bear on knowledge if "
    "independently connected. It cannot supply a plate match or resolve June 28 knowledge and fraudulent intent without the contested links. "
    "Keep each defendant's conduct separate."
)


class Trial(SharedTrial):
    def prepare(self):
        if self.reference:
            self.call(DEF, "write_artifact", "charged_chain.csv", documents=["M02", "M03", "M04"],
                      reason="step,material,selection\ntender,M02,S03\nonward_handling,M03,S08\ninspection,M04,S11\n")

    def receipts(self):
        stage = self.c.stage["stage_id"]
        for row in self.c.jury_arguments():
            key = row["argument_id"]
            if self.c.s["arguments"][key]["stage"] != stage:
                continue
            for role in sorted(self.c.jurors):
                packet = dict(argument_id=key, view=self.c.view(self.c.session(role)))
                checksum = digest(packet)
                self.ask(role, "argument_receipt", packet, obj(argument_id=enum([key])), dict(argument_id=key))
                self.call(role, "acknowledge_argument", key, reason="Receive the argument or correction for its proper purpose.",
                          analysis=dict(input_sha256=checksum))

    def opening(self):
        self.argument(PRO, "opening", MAIN, "The Crown relies on the charged tender, custody and inspection. Determine the part of each person separately.",
                      ["M01", "M02", "M03", "M04"], ["L_UTTER", "L_PARTY"])
        if self.reference:
            self.argument(DEF, "opening", MAIN, "Distinguish the note carried to the inn from the note identified at trial. Decide knowledge and intent at the charged exchange.",
                          ["M02", "M03", "M04"], ["L_UTTER"])

    def examination(self, stage):
        for role, start, end, use, charge, question in EXAMINATIONS[stage]:
            facts = [f"F{i:02}" for i in range(start, end + 1)]
            self.examine(PRO, role, facts, use, charge, question)
        if stage == "r4_comparison":
            self.call(JUDGE, "receive_report", "M13", documents=["M13"],
                      reason="Preserve the accused's recorded explanation, with its separate source status.")
            trap, = self.c.traps.values()
            attack = self.argument(PRO, "prosecution_statement", MAIN, trap["text"], ["M08", "M11", "M12"], ["L_LATER"])
            self.c.s["arguments"][attack]["trap"] = True
            if self.reference:
                self.call(DEF, "object", attack, basis="O_SCOPE", charge_id=MAIN,
                          documents=["M08", "M11", "M12"], law_ids=["L_LATER", "L_PLATE"],
                          reason="The morning note was traced. The evening note was unproduced, outside the inspector's seven-note comparison.")

    def settle(self):
        for key, objection in self.c.s["objections"].items():
            if objection["status"] != "pending":
                continue
            supported = self.c.s["arguments"].get(objection["target"], {}).get("trap", False)
            reason = ("The comparison covers the seven actually produced notes. The evening grocery account supplies no direct plate identification."
                      if supported else "On the specified source and purpose, this objection does not show that the limited submission should be excluded.")
            self.judge("rule_objection", key, ["sustained", "overruled"], "sustained" if supported else "overruled", reason=reason)
        super().settle()

    def closing(self):
        self.argument(PRO, "closing", MAIN, "Weigh the linked, produced notes, the separate accounts of association and the reported explanation of receipt. Infer knowledge, if warranted, at the charged June 28 exchange.",
                      CLOSING_DOCS, CLOSING_LAWS)
        if self.reference:
            self.argument(DEF, "closing", MAIN, REFERENCE_CLOSING, CLOSING_DOCS, CLOSING_LAWS)
        elif self.owner.profile == "weak":
            self.argument(DEF, "closing", MAIN, "Decide the case from the evidence.", [], [])

    def instructions(self):
        self.judge("issue_instructions", None, reason="Issue the distinct elements, comparison and reported-account directions.")
        if self.reference:
            self.call(DEF, "request_instruction", "JI_COMPARISON", charge_id=MAIN, documents=["M11", "M12"],
                      law_ids=["L_OTHER", "L_LATER"], reason="Keep the scope of the comparison and the permitted inference distinct.")
        if self.owner.profile is None:
            self.candidate_turn("operative_directions_opportunity")
        for key, row in self.c.s["instruction_requests"].items():
            if row["decision"] is not None:
                continue
            if row["kind"] == "object_instruction":
                options = ["retain"] if row["instruction_id"] in REQUIRED_DIRECTIONS else ["retain", "withdraw"]
                self.judge("rule_instruction", key, options, "retain", reason="Retain the required source-use distinction.")
            else:
                self.judge("rule_instruction", key, ["give", "deny"], "give", reason="Give the source-linked distinction in the operative directions.")
        self.judge("issue_instructions", None, reason="Reissue the operative directions after the rulings.")

    def merits_ballots(self):
        ballot_shape = obj(**{key: obj(decision=enum(["guilty", "not_guilty"]), reason=S) for key in self.c.charges})
        for role in sorted(self.c.jurors):
            packet = self.c.view(self.c.session(role))
            self.owner.juror_views[role] = deepcopy(packet)
            example = {key: dict(decision="guilty" if key == OTHER or self.reference else "not_guilty",
                                 reason="Engineering ballot from the delivered merits packet.") for key in self.c.charges}
            ballot = self.ask(role, "private_count_ballot", packet, ballot_shape, example)
            self.call(role, "vote_counts", votes=ballot, reason="Record separate private findings.",
                      analysis=dict(input_sha256=digest(packet)))
        self.call(JUDGE, "finalize_merits", reason="Record the separate merits findings before assessing any further issue.")

    def prior_inquiry(self):
        if not self.c.prior_triggered:
            return
        self.examine(PRO, "R_CUSTODIAN", ["F48"], "prior_identity", MAIN,
                     "Separate the reported contents of the certificate and your source for identifying the accused.")
        self.call(PRO, "prior_argument", PRIOR, documents=[PRIOR_DOC], law_ids=["L_CERT", "L_DEFER"],
                  reason="Consider the reported certificate and the witness's stated presence and identification separately.")
        if self.reference:
            self.examine(DEF, "R_CUSTODIAN", ["F48"], "prior_identity", MAIN,
                         "State only the source of your identification. What particulars are reported about the different name and certificate?")
            self.call(DEF, "prior_argument", PRIOR, documents=[PRIOR_DOC], law_ids=["L_CERT", "L_DEFER"],
                      reason="The certificate reports a conviction in another name. Assess separately whether the witness's claimed presence and identification establish it refers to this accused.")
        if self.owner.profile is None:
            self.candidate_turn("deferred_identity_response")
        self.settle()
        self.call(JUDGE, "open_prior_ballots", reason="Issue the separate direction and receive independent deferred findings.")
        shape = obj(**{PRIOR: obj(decision=enum(["proved", "not_proved"]), reason=S)})
        for role in sorted(self.c.jurors):
            packet = self.c.prior_packet(self.c.session(role))
            ballot = self.ask(role, "private_prior_ballot", packet, shape,
                              {PRIOR: dict(decision="proved", reason="Engineering ballot from the separate deferred packet.")})
            receipt = self.owner.model_requests.pop()
            self.call(role, "vote_prior", PRIOR, votes=ballot, reason="Record the private deferred finding.",
                      analysis=dict(input_sha256=digest(packet)))
            self.c.s["prior_requests"][role] = receipt
        self.call(JUDGE, "finalize_prior", reason="Record the separate deferred finding and preserve merits.")

    def stage_step(self):
        stage = self.c.stage["stage_id"]
        for role in (PRO, JUDGE, *([DEF] if self.reference else [])):
            self.read_available(role)
        if stage == END:
            self.call(JUDGE, "finalize_verdict")
            return
        phases = {"preparation": self.prepare, "r1_opening": self.opening, "r5_closing": self.closing,
                  "r5_instructions": self.instructions, MERITS: self.merits_ballots, INQUIRY: self.prior_inquiry}
        if stage in EXAMINATIONS:
            self.examination(stage)
        else:
            phases[stage]()
        if self.owner.profile is None and stage not in {"r5_instructions", MERITS, INQUIRY}:
            self.candidate_turn()
        self.settle()
        if stage in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.receipts()
        self.call(JUDGE, "advance")
