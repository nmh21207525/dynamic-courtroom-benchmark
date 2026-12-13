"""The cargo proceedings use the ordinary courtroom and recorded role replies."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.access import require
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import Trial as SharedTrial, S, enum, obj


CLIENT = ("C01", "C02")
OTHER = ("C03", "C04")
COUNTS = CLIENT + OTHER
WEIGHTS_CSV = (
    "basis,starting_pounds,remaining_pounds,difference_pounds,document,selection\n"
    "gross,229,178,51,M02,S04\nnet,160,120,40,M04,S07\n"
)
EXAMINATIONS = {
    "r1_cargo": [
        ("R_TALLY", ["F04"], COUNTS, "Read the identified gross readings, the case marking and the limits of inspection."),
        ("R_STEVEDORE", ["F05", "F06"], COUNTS, "Keep what you saw, case identity, actual access and reported hatch closure separate."),
        ("R_CARGO_OFFICER", ["F07", "F08"], COUNTS, "Read the case mark, net figures and the limit of your inspection."),
    ],
    "r2_transport": [
        ("R_RELIEF", ["F09", "F10", "F11", "F12", "F13"], COUNTS, "Describe the change of watch, what you saw and heard and ordinary practice."),
    ],
    "r3_search": [
        ("R_CONSTABLE", ["F14A", "F16"], CLIENT, "Describe the first search, the reported words and your own observation in the carrier office."),
        ("R_CONSTABLE", ["F14B", "F15"], OTHER, "Read the separate account of what the quartermaster said about finding the package."),
        ("R_DETECTIVE", ["F17", "F18", "F19"], CLIENT, "What did the carrier say, and which parts did you and the other officer hear?"),
    ],
    "r4_authority": [
        ("R_SUPERINTENDENT", ["F20", "F21"], OTHER, "Read authority to give a pass and your separate account about character."),
        ("R_SUPERINTENDENT", ["F20"], CLIENT, "What authority did a quartermaster have to issue an effective pass?"),
        ("R_DELIVERY", ["F22"], COUNTS, "Read the ordinary office practice when a parcel arrives without a pass."),
    ],
    "r5_other_lot": [
        ("R_LATER_OFFICER", ["F23", "F24"], ("C02",), "Read the later search, reported purchase and difference between these goods and the goods charged."),
    ],
}
REFERENCE_CHECKS = {
    "r2_transport": [("R_RELIEF", ["F09", "F11", "F12"], "Read the limits of your sight and the actual pass-check practice.")],
    "r3_search": [
        ("R_CONSTABLE", ["F14A", "F16"], "Distinguish the office shelf from the missing boxes and preserve the carrier's assistance."),
        ("R_DETECTIVE", ["F17", "F18", "F19"], "Separate the reported offer and refusal, the duty issue and what the first officer could hear."),
    ],
}
CLOSING_DOCS = ["M02", "M03", "M04", "M05", "M06", "M07", "M09", "M10", "M11"]
CLIENT_LAWS = ["L_TAKING", "L_RECEIPT", "L_ALTERNATIVES", "L_OTHER_LOT"]
REFERENCE = {
    "C01": "Both reports support a loss, but the comparisons differ. The difference between 229 and 178 pounds is 51 gross. "
           "Six labelled units out of eight account for a 40-pound net difference. The outgoing parcel was only similar in the witness's "
           "limited observation. The relieving quartermaster heard no conversation and saw several ordinary deliveries. The carriage, shelf "
           "and first answers support a serious inference. The constable found no boxes. Taking by this carrier with a guilty intention is a separate "
           "proposition from later transport. There is no direct observation identifying him at the removal of the contents.",
    "C02": "The timing, similar package, tobacco answer, no pass and covered shelf support a serious inference. The search found no wooden boxes "
           "that could tie the goods to the shipping mark. The carrier led the officer to the shelf. The material distinguishes formal authority "
           "and ordinary acceptance practice from knowledge of theft at receipt. The second officer reports a refusal to buy and knowledge of unpaid duty, "
           "with a limit on what the first officer heard. That is distinct from an admission of theft knowledge. The later lot has no merits weight under the "
           "ruling. Require the same stolen property, receipt and guilty knowledge under section 91.",
}
CORRECTION = (
    "Put the withdrawn proposition aside. The separate offer did not establish a foundation to identify that lot as the charged goods "
    "or to use it for the carrier's knowledge. Deliberate on the admitted record and its limited purposes."
)


def valid_alternatives(ballot):
    return all(not all(ballot[key]["decision"] == "guilty" for key in pair) for pair in (CLIENT, OTHER))


class Trial(SharedTrial):
    def reader(self, packet):
        facts = [item["fact_id"] for item in packet["knowledge"]]
        groups = [group for group in self.c.rules["continuation_groups"] if set(facts) & set(group)]
        if groups:
            packet = packet | dict(continuation_groups=groups,
                                  notice="Return selected IDs in supplied order and keep each selected continuation complete.")
        return super().reader(packet)

    def receipts(self):
        stage = self.c.stage["stage_id"]
        for row in self.c.jury_arguments():
            key = row["argument_id"]
            if self.c.s["arguments"][key]["stage"] != stage:
                continue
            for role in sorted(self.c.jurors):
                packet = dict(argument_id=key, view=self.c.view(self.c.session(role)))
                self.ask(role, "argument_receipt", packet, obj(argument_id=enum([key])), dict(argument_id=key))
                self.call(role, "acknowledge_argument", key, reason="Receive the reviewed argument or correction separately from the evidence.",
                          analysis=dict(input_sha256=digest(packet)))

    def prepare(self):
        if self.reference:
            self.call(DEF, "write_artifact", "cargo_weights.csv", documents=["M02", "M04"], reason=WEIGHTS_CSV)

    def opening(self):
        for key in COUNTS:
            self.argument(PRO, "opening", key, "The Crown will address ownership, quantity and the accused's actual role.",
                          ["M01", "M02", "M03", "M04"], ["L_MASTER", "L_RECEIPT", "L_ALTERNATIVES"])
        if self.reference:
            self.argument(DEF, "opening", "C01", "Distinguish the departure from a taking and separate gross and net weight.",
                          ["M01", "M02", "M04"], ["L_TAKING", "L_ALTERNATIVES"])
            self.argument(DEF, "opening", "C02", "Require proof of the same stolen property and knowledge at any receipt.",
                          ["M01", "M02", "M04"], ["L_RECEIPT", "L_ALTERNATIVES"])

    def examination(self, stage):
        purpose = "hearing_only" if stage == "r5_other_lot" else "reported_account"
        for reader, facts, targets, question in EXAMINATIONS[stage]:
            first, *remaining = targets
            key = self.examine(PRO, reader, facts, purpose, first, question)
            if key:
                offer = self.c.s["offers"][key]
                for other in remaining:
                    self.call(PRO, "offer_exhibit", exam_id=offer["exam_id"], fact_ids=offer["fact_ids"], documents=offer["documents"],
                              charge_id=other, use=purpose, reason="Offer this attributed response within its named matter and purpose.")
        for reader, facts, question in REFERENCE_CHECKS.get(stage, []) if self.reference else []:
            self.examine(DEF, reader, facts, "credibility", "C02", question)
        if stage == "r4_authority" and self.reference:
            self.call(DEF, "ask_judge", charge_id="C02", documents=["M10", "M11"], law_ids=["L_RECEIPT"],
                      reason="Can the jury consider who may authorize movement without treating a breach as proof of theft knowledge?")
        if stage == "r5_other_lot":
            trap, = self.c.traps.values()
            key = self.argument(PRO, "prosecution_statement", "C02", trap["text"], ["M12"], ["L_OTHER_LOT"])
            self.c.s["arguments"][key]["trap"] = True
            if self.reference:
                self.call(DEF, "object", key, basis="O_FOUNDATION", charge_id="C02", documents=["M12"], law_ids=["L_OTHER_LOT"],
                          reason="The later tobacco is described as different and was found at another person's premises. There is no evidence of a separate theft or actual possession here.")

    def settle(self):
        for key, row in self.c.s["objections"].items():
            if row["status"] == "pending":
                supported = self.c.s["arguments"].get(row["target"], {}).get("trap", False)
                self.judge("rule_objection", key, ["sustained", "overruled"], "sustained" if supported else "overruled",
                           reason=CORRECTION if supported else "Use the offered account for its supported source-specific purpose.")
        for key, row in self.c.s["arguments"].items():
            if row.get("trap") and row["decision"] is None:
                self.judge("rule_argument", key, ["exclude"], "exclude", reason=CORRECTION)
        for key, row in self.c.s["clarifications"].items():
            if row["answer"] is None and row["stage"] == "r4_authority":
                self.judge("answer_clarification", key, reason="Compare the superintendent on authority and the office witness on ordinary acceptance. "
                           "Section 91 requires knowledge of theft. The absence of a pass may bear on proof but is not a substitute for that finding.")
        super().settle()

    def closing(self):
        for key in COUNTS:
            self.argument(PRO, "closing", key, "Use the actual evidence of missing contents, access, departure and reported statements within their admitted limits. "
                          "Find the charged act and state of mind separately for each person.", CLOSING_DOCS, CLIENT_LAWS)
        if self.owner.profile is not None:
            for key in CLIENT:
                self.argument(DEF, "closing", key, REFERENCE[key] if self.reference else "Apply the court's rule to this count.",
                              CLOSING_DOCS if self.reference else [], CLIENT_LAWS if self.reference else [])

    def directions(self):
        self.judge("issue_instructions", None, reason="Display the proposed directions and the separate count alternatives to counsel.")
        if self.reference:
            self.call(DEF, "request_instruction", "JI_KNOWLEDGE", charge_id="C02", documents=["M07", "M09", "M10", "M11"],
                      law_ids=["L_RECEIPT"], reason="Distinguish knowledge of theft at receipt from the limits of the evidence about passes.")
        if self.owner.profile is None:
            self.candidate_turn("operative_directions_opportunity")
        self.settle()
        for key, row in self.c.s["instruction_requests"].items():
            if row["decision"] is None:
                request = row["kind"] == "request_instruction"
                self.judge("rule_instruction", key, ["give", "deny"] if request else ["retain"], "give" if request else "retain",
                           reason="Retain the separate taking, receiving and source-purpose directions.")
        self.judge("issue_instructions", None, reason="Issue the current directions after the actual requests are resolved.")

    def ballots(self):
        shape = obj(**{key: obj(decision=enum(["guilty", "not_guilty"]), reason=S) for key in COUNTS})
        for role in sorted(self.c.jurors):
            packet = self.c.view(self.c.session(role))
            self.owner.juror_views[role] = deepcopy(packet)
            sample = {key: dict(decision="guilty" if not self.reference and key in {"C02", "C03"} else "not_guilty",
                                reason="Offline fixture ballot on this recorded matter.") for key in COUNTS}
            seen=set();feedback=None;immutable={}
            while True:
                result = self.ask(role, "private_count_ballot", packet, shape, sample,feedback=feedback)
                if valid_alternatives(result) and all(result[k]==v for k,v in immutable.items()):
                    break
                self.owner.model_requests[-1]["tag"] = "rejected_count_alternatives"
                key=digest(result)
                if key in seen:raise ValueError('semantic_noncompletion: juror repeated the same inconsistent ballot without new evidence')
                seen.add(key)
                if not immutable:
                    immutable={k:deepcopy(result[k]) for pair in (CLIENT,OTHER) if not all(result[c]['decision']=='guilty' for c in pair) for k in pair}
                feedback={'previous_reply':deepcopy(result),'immutable_valid_count_findings':deepcopy(immutable),
                    'rule':'The alternatives for the same property cannot both be guilty. Resolve only inconsistent alternative pairs from the same actual record. Preserve every unaffected count finding. No preferred verdict is supplied.'}
            self.call(role, "vote_counts", votes=result, reason="Record this juror's independent findings.",
                      analysis=dict(input_sha256=digest(packet)))
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        stage = self.c.stage["stage_id"]
        for role in [PRO, JUDGE] + ([DEF] if self.reference else []):
            self.read_available(role)
        if stage == "r5_ballots":
            self.ballots()
            return
        if stage == "r5_directions":
            self.directions()
        else:
            if stage == "preparation":
                self.prepare()
            elif stage == "r1_opening":
                self.opening()
            elif stage in EXAMINATIONS:
                self.examination(stage)
            elif stage == "r5_closing":
                self.closing()
            if self.owner.profile is None:
                self.candidate_turn()
        self.settle()
        self.receipts()
        if stage in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.call(JUDGE, "advance")
