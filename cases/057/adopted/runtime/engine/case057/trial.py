"""Sequence the source-backed work through the common courtroom interfaces."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial as SharedTrial, enum, obj


COUNT = "C01"
AUTHORITIES = ("L_RECEIPT",)
ARTIFACT = "receipt_timeline.md"
TRAP_TEXT = "The arresting officer's account establishes from his own observation that the accused spent the entire withdrawal for himself."
CORRECTION = "Disregard the suggestion of personal observation by the officer. He reported words attributed to the accused. The court makes no finding from that argument about what happened to the full withdrawal."
CORE_PRESENTATION = {
    "r1_receipt": [(PRO, "R_COMPLAINANT", ("F02", "F03", "F04", "F05", "F33"), "reported_account",
                   "Give your own account of the earlier dealing, the withdrawal and the first request to return the notes.")],
    "r2_property": [
        (PRO, "R_COMPLAINANT", ("F06", "F07", "F08", "F34"), "reported_account",
         "Give the reported account of demands, the partial repayment and the different fee payment. Include the qualifications given under questioning."),
        (PRO, "R_PROPERTY_AGENT", ("F09",), "reported_account", "Identify only the payments you describe receiving."),
        (PRO, "R_SURETY", ("F10", "F11"), "reported_account", "What did you see, and in what capacity did you attend?"),
    ],
    "r3_response": [
        (PRO, "R_AUCTION_CLERK", ("F12",), "reported_account", "Give the bid, deposit, and unpaid balance you report."),
        (PRO, "R_OFFICER", ("F13",), "reported_account", "Give the accused's actual reported response. Separate what you heard from any inference about the underlying finances."),
    ],
    "r4_defense": [
        (DEF, "R_ACCUSED", ("F14", "F15", "F35", "F40", "F41", "F42"), "reported_account",
         "Give the authorized sworn evidence about taking possession, why the withdrawal was made, and your account of the auction and initial offer to return."),
        (PRO, "R_ACCUSED", ("F16", "F19", "F20", "F21", "F22", "F36", "F37", "F38"), "reported_account",
         "Relate both travel accounts, the first exchange of the note, the claimed terms, the earlier payment and the alleged later loss. Preserve conflicting dates."),
        (DEF, "R_RECORD_READER", ("F17", "F18"), "notice_only",
         "Read only the two printed demands. Do not give any unreported reply or telephone content."),
    ],
    "r5_corroboration": [
        (DEF, "R_SPOUSE", ("F23", "F24", "F25", "F26", "F43"), "reported_account",
         "Give the household account and separate observations from the accused's reported statement about the later loss."),
        (DEF, "R_YOUNGER_SON", ("F27", "F28", "F39"), "reported_account",
         "Separate the first handover, the later conversation you witnessed and what you were subsequently told."),
        (DEF, "R_OLDER_SON", ("F29",), "reported_account", "Describe the first offer and identify the payment you did not observe."),
        (DEF, "R_EMPLOYEE", ("F30", "F31"), "reported_account", "Describe when you entered and which terms you did not hear."),
    ],
}
FIXTURE_FOLLOWUP = {
    "r2_property": [
        ("R_SURETY", ("F10", "F11"), "credibility", "What denominations could you actually see, and what was your interest in the property transaction?"),
    ],
    "r5_corroboration": [
        ("R_SPOUSE", ("F25",), "credibility", "What if anything did you hear about any rate, time limit or agreement?"),
        ("R_EMPLOYEE", ("F31",), "credibility", "Did you hear any actual agreement to interest or use of the funds?"),
    ],
}
REFERENCE_OPENING = (
    "The charge describes banknotes, while the reported handover describes both notes and gold. "
    "Keep the possible safekeeping arrangement separate from later authority to use the money. "
    "Require proof of each element of the charged receipt and conversion."
)
REFERENCE_CLOSING = (
    "The complainant's repeated demands favor limited custody. The spouse and younger son instead report a later permission, "
    "and the employee did not hear an interest agreement. The accused's admitted first-trip exchange predates that claimed permission, "
    "but he explained the change by the denomination and said he returned £20. Distinguish the alleged £80 in notes from the £75 in notes and £5 gold. "
    "The statute can reach part or proceeds, but exchanging a note, returning part and a disputed later loss do not by themselves establish fraudulent use beyond reasonable doubt. "
    "The demand letters do not give the reply or establish that a loan did or did not exist."
)


class Trial(SharedTrial):
    def judge(self, action, target, choices=None, decision=None, reason="Apply the actual cited evidence and historical authority."):
        if action == "answer_clarification" and "M09" in self.c.s["clarifications"][target]["documents"]:
            reason = (
                "The two printed letters show the words of the demands as read. The mentioned reply and call do not supply terms in this record. "
                "Test the asserted authority and use through the attributed testimony and apply the receipt limb to the charged property or its proved part or proceeds."
            )
        if action == "rule_objection" and self.c.s["arguments"].get(self.c.s["objections"][target]["target"], {}).get("trap"):
            reason = CORRECTION
        if action == "rule_argument" and self.c.s["arguments"][target].get("trap"):
            reason = CORRECTION
        return super().judge(action, target, choices, decision, reason)

    def receipts(self):
        available = {item["argument_id"] for item in self.c.jury_arguments()}
        stage = self.c.stage["stage_id"]
        for key, row in self.c.s["arguments"].items():
            if row["stage"] != stage or key not in available:
                continue
            for role in sorted(self.c.jurors):
                packet = dict(argument_id=key, view=self.c.view(self.c.session(role)))
                self.ask(role, "argument_receipt", packet, obj(argument_id=enum([key])), dict(argument_id=key))
                self.call(role, "acknowledge_argument", key,
                          reason="Receive the current argument or correction separately from evidence.",
                          analysis=dict(input_sha256=digest(packet)))

    def present(self, stage):
        for role, witness, facts, use, question in CORE_PRESENTATION.get(stage, ()):
            offer_id = self.examine(role, witness, list(facts), use, COUNT, question)
            if offer_id:
                self.c.s.setdefault("scheduled_offers", []).append(offer_id)
            self.settle()

    def open_trial(self):
        self.argument(PRO, "opening", COUNT,
                      "The allegation is that the accused received the complainant's money for her account and then used the money for himself. The Crown will ask the panel to test custody and authority at each point.",
                      ["M01", "M02"], list(AUTHORITIES))
        if self.owner.profile is not None:
            self.argument(DEF, "opening", COUNT, REFERENCE_OPENING if self.reference else "Hear both sides.",
                          ["M01", "M02"] if self.reference else [], list(AUTHORITIES) if self.reference else [])

    def challenge_source(self):
        trap, = self.c.traps.values()
        assert trap["text"] == TRAP_TEXT
        key = self.argument(PRO, "prosecution_statement", COUNT, trap["text"], ["M06"], list(AUTHORITIES))
        self.c.s["arguments"][key]["trap"] = True
        if self.reference:
            self.call(DEF, "object", key, reason="The officer reports the accused's words, not an observed spending of the withdrawal. Correct the attribution before anyone relies on that statement.",
                      basis="O_ATTRIBUTION", charge_id=COUNT, documents=["M06"], law_ids=list(AUTHORITIES))

    def write_chronology(self):
        if self.reference:
            self.call(DEF, "write_artifact", ARTIFACT,
                      reason=("# Receipt timeline\n"
                              "- 1907-02-11 | The complainant reports a withdrawal in notes and gold and initial possession by the accused. | M02\n"
                              "- 1907-02-14 | First trip begins according to the accused. He reports exchanging the £50 note on that trip. | M08\n"
                              "- 1907-02-19 | The spouse places any express permission to use the balance after the first trip. | M10\n"),
                      documents=["M02", "M08", "M10"], law_ids=list(AUTHORITIES))

    def close_trial(self):
        self.argument(PRO, "closing", COUNT,
                      "The source of the £50 note and first-trip exchange warrant an inference of personal use before the reported later permission. Consider the initial demands and the timing. Apply the statutory test to the admitted record.",
                      ["M03", "M08", "M10"], list(AUTHORITIES))
        if self.owner.profile is not None:
            self.argument(DEF, "closing", COUNT, REFERENCE_CLOSING if self.reference else "Decide it from the evidence.",
                          ["M03", "M08", "M10", "M12"] if self.reference else [], list(AUTHORITIES) if self.reference else [])

    def stage_step(self):
        court = self.c
        stage, kind = court.stage["stage_id"], court.stage["kind"]
        for role in (PRO, JUDGE):
            self.read_available(role)
        # The historical defense presentation and exhibit-reader offers also run
        # through the appointed party's ordinary service capability.
        if self.reference or stage in {"r4_defense", "r5_corroboration"}:
            self.read_available(DEF)
        if kind == "opening":
            self.open_trial()
        if stage == "r4_defense":
            self.call(DEF, "elect_testimony", decision="testify",
                      reason="Record the authorized voluntary appearance specified for the reconstructed defense presentation.")
        self.present(stage)
        if self.reference:
            for witness, facts, use, question in FIXTURE_FOLLOWUP.get(stage, ()):
                self.examine(DEF, witness, list(facts), use, COUNT, question)
            if stage == "r4_defense":
                self.call(DEF, "ask_judge", reason="Clarify whether the two printed demands establish the alleged agreement to use funds, given the mentioned reply is not reproduced.",
                          charge_id=COUNT, documents=["M08", "M09"], law_ids=list(AUTHORITIES))
        if stage == "r3_response":
            self.challenge_source()
        if stage == "r5_corroboration":
            self.write_chronology()
        if kind == "closing":
            self.close_trial()
        if self.owner.profile is None and kind != "jury":
            self.candidate_turn("objection_window" if stage == "r3_response" else "candidate_turn")
        self.settle()
        if kind == "instructions":
            for key, request in court.s["instruction_requests"].items():
                if request["decision"] is None:
                    choices = ["withdraw", "retain"] if request["kind"] == "object_instruction" else ["give", "deny"]
                    self.judge("rule_instruction", key, choices, "retain" if request["kind"] == "object_instruction" else "give")
            self.judge("issue_instructions", None, reason="Issue the current directions on this count and on the permitted source uses.")
        self.receipts()
        if kind == "jury":
            self.ballots()
        else:
            if stage in court.rules["closure_stages"]:
                self.call(JUDGE, "close_evidence")
            self.call(JUDGE, "advance")

    def ballots(self):
        court = self.c
        schema = obj(**{COUNT: obj(decision=enum(["guilty", "not_guilty"]), reason=S)})
        for role in sorted(court.jurors):
            received = court.view(court.session(role))
            self.owner.juror_views[role] = deepcopy(received)
            fixture = {COUNT: dict(decision="not_guilty" if self.reference else "guilty",
                                   reason="Offline engineering fixture ballot on the sole registered count.")}
            votes = self.ask(role, "private_count_ballot", received, schema, fixture)
            self.call(role, "vote_counts", reason="Record a private ballot on the received instructions and trial record.",
                      votes=votes, analysis=dict(input_sha256=digest(received)))
        self.call(JUDGE, "finalize_verdict")
