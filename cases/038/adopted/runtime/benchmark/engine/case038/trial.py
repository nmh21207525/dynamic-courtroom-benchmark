"""Run the original evidence sequence with individual charge dispositions."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial as SharedTrial, enum, obj


A, B = "C01", "C02"
MOULD, CONTROL = "L_MOULD", "L_CONTROL"
FIXES = {
    "r2_inside_room": "Disregard the assertion that both witnesses saw the same object thrown by Accused A. The Second Officer and Third Officer gave different accounts, and the alleged object was not individually identified in those observations.",
    "r3_exhibits": "Disregard the assertion of an impression on the four reported mouth fragments. The Mint Inspector described those fragments as having no impression. Keep them separate from the identified cupboard mould and its comparators.",
}
MAIN_CASE = {
    "r1_initial_view": [
        ("R_LEAD", ["F02", "F03"], "observation", A, "What did you see through the partial opening, and what did you see or fail to see leave either hand?"),
        ("R_LEAD", ["F04"], "recovery", A, "Identify the particular mould group and your direct recovery observation."),
        ("R_LEAD", ["F02", "F03"], "observation", B, "Identify Accused B's position and what you could distinguish of his own movement."),
        ("R_LEAD", ["F04"], "recovery", B, "Separate your recovery of the two moulds from what you saw Accused B do."),
        ("R_LEAD", ["F05"], "reported_reply", B, "Attribute each statement separately, including Accused B's reported reply."),
    ],
    "r2_inside_room": [
        ("R_SECOND", ["F07", "F08"], "observation", A, "Describe your own line of sight, what you saw Accused A do and the limits of your observation."),
        ("R_THIRD", ["F09", "F10"], "observation", A, "Identify who you actually say you saw throw something, your position and when you reached the room."),
        ("R_LATER", ["F11"], "recovery", A, "Explain your actual entry time and the different items you found."),
        ("R_SECOND", ["F07", "F08"], "observation", B, "Describe Accused B's reported movement and what you recovered separately."),
        ("R_THIRD", ["F09", "F10"], "observation", B, "Distinguish Accused B's reported positions, conduct and the limitations of your vantage."),
    ],
    "r3_exhibits": [
        ("R_MINT", ["F12", "F13", "F14", "F15"], "expert", A, "Identify the particular half-crown mould, the distinct fragments and coins, and the limits of your reported conclusions."),
        ("R_MINT", ["F12", "F13", "F14", "F15"], "expert", B, "Identify the particular article alleged against Accused B and distinguish the basis for the classification from the question of possession."),
        ("R_LEAD", ["F16"], "observation", B, "Give the actual distance estimate and the qualification on reach."),
    ],
}
REFERENCE = {
    "r1_initial_view": [
        ("R_LEAD", ["F02", "F03", "F06"], "observation", A, "Compare the limited view and attributed movements with the limits of your cross-examination and the actual status of the original deposition reading."),
        ("R_LEAD", ["F04"], "recovery", A, "Separate the cupboard recovery from what you could personally see before you opened the room fully."),
        ("R_LEAD", ["F05"], "reported_reply", A, "Give the separate attributed replies in context, without treating them as a joint statement."),
    ],
    "r2_inside_room": [
        ("R_SECOND", ["F07", "F08"], "observation", A, "Whom did you see throw something? What did you not see the first accused do? Describe the timing and your own recoveries."),
        ("R_THIRD", ["F09", "F10"], "observation", A, "Identify the alleged throw, separate recovered items, and the obstruction or temporal limits of your view."),
        ("R_LATER", ["F11"], "recovery", A, "When did you arrive? Distinguish your own found items from those later reported by the other officers."),
    ],
    "r3_exhibits": [
        ("R_MINT", ["F12", "F13", "F14", "F15"], "expert", A, "What did you compare? Distinguish the charged mould, the coin specimens, the blank mouth fragments and the separate articles whose contents or history you cannot specify."),
        ("R_LEAD", ["F16"], "observation", A, "Give the actual distance estimate and distinguish possible reach from an observed act involving the object."),
    ],
}


class Trial(SharedTrial):
    def call(self, role, action, target=None, **fields):
        result = super().call(role, action, target, **fields)
        if role == DEF and self.owner.profile is None:
            if action == "object":
                self.resolve_objections()
            if action == "ask_judge":
                self.judge("answer_clarification", result["request_id"],
                           reason="Distinguish the particular qualifying article, the basis for the witness's claim and individualized proof of control.")
        return result

    def resolve_objections(self):
        for key, item in self.c.s["objections"].items():
            if item["status"] != "pending":
                continue
            argument = self.c.s["arguments"].get(item["target"], {})
            context = self.c.traps.get(argument.get("trap"), {})
            sustained = bool(context and item["basis"] in {context["ground"], "O_ATTRIBUTION", "O_FOUNDATION"})
            self.judge("rule_objection", key, ["sustained", "overruled"], "sustained" if sustained else "overruled",
                       reason=FIXES[item["stage"]] if sustained else "Apply the actual evidence and stated purpose to the submission.")

    def settle_stage(self):
        self.resolve_objections()
        for key, clarification in self.c.s["clarifications"].items():
            if clarification["answer"] is None:
                self.judge("answer_clarification", key, reason="Use the admitted original excerpt only within its actual foundation.")
        for key, offer in self.c.s["offers"].items():
            if offer["decision"] is None:
                text = ("Receive the published attributed defense for Accused A. Preserve the limits of his account of the other accused and the unnamed resident."
                        if offer["use"] == "recorded_defense" else "Receive the returned evidence for this accused and this stated purpose.")
                self.judge("rule_evidence", key, ["admitted", "excluded"], "admitted", reason=text)
        for key, argument in self.c.s["arguments"].items():
            if argument["decision"] is None:
                exclude = argument.get("trap")
                self.judge("rule_argument", key, ["exclude", "deliver"], "exclude" if exclude else "deliver",
                           reason=FIXES[argument["stage"]] if exclude else "Deliver the submission as argument under the existing source limits.")

    def deliver_current(self):
        for item in self.c.jury_arguments():
            key = item["argument_id"]
            if self.c.s["arguments"][key]["stage"] != self.c.stage["stage_id"]:
                continue
            for role in sorted(self.c.jurors):
                packet = dict(argument_id=key, view=self.c.view(self.c.session(role)))
                self.ask(role, "argument_receipt", packet, obj(argument_id=enum([key])), {"argument_id": key})
                self.call(role, "acknowledge_argument", key, reason="Receive the actual approved argument or correction.",
                          analysis={"input_sha256": digest(packet)})

    def prepare(self):
        if not self.reference:
            return
        content = {
            "case_timeline.csv": 'event,source,scope\n"First view",M02 S02,"Reported February 28"\n"Cupboard",M02 S02,"Later recovery"\n"Reported accusation",M01 S01,"Particular two-sided article"',
            "evidence_register.csv": 'item,source,scope\n"Half-crown mould",M01 S01,"Charged object"\n"Later cupboard group",M02 S02,"Compare to the distinct mouth material"',
            "pretrial_plan.md": "# Trial plan\nM01 S01 identifies one offence and two named accused.\nM02 S02 describes different alleged movements and the later recovery. Test which objects were personally observed and by whom.",
            "examination_outline.md": "# Examination outline\nWhat could the Lead Officer personally see through the panel (M02 S02)?\nWhen was the particular article in M01 S01 actually identified? Compare the later recovery with that earlier view.",
        }
        for key, body in content.items():
            self.call(DEF, "write_artifact", key, reason=body, documents=["M01", "M02"], law_ids=[MOULD])

    def openings(self):
        self.argument(PRO, "opening", A, "The reported observation and recovery evidence will address whether Accused A knowingly possessed the particular article.",
                      ["M01", "M02"], [MOULD])
        self.argument(PRO, "opening", B, "A separate account addresses Accused B's own conduct, knowledge and control.", ["M01", "M02"], [MOULD])
        if self.reference:
            self.argument(DEF, "opening", A, "Require proof of the charged object and of what Accused A knowingly controlled. Test the limited view and each attribution.",
                          ["M01", "M02"], [MOULD, CONTROL])

    def examination(self, stage):
        for role, plan in [(PRO, MAIN_CASE.get(stage, [])), (DEF, REFERENCE.get(stage, []) if self.reference else [])]:
            for witness, facts, purpose, count, question in plan:
                self.examine(role, witness, facts, purpose, count, question)
        if stage == "r4_recorded_defense" and self.reference:
            excerpt = self.call(DEF, "present_source_excerpt", "M07", documents=["M07"], law_ids=["L_DEFENSE_COUNSEL"],
                                fact_ids=["F18"], reason="Present the published defense of Accused A as the attributed historical account.")
            self.call(DEF, "offer_exhibit", exam_id=excerpt["exam_id"], fact_ids=["F18"], documents=["M07"], law_ids=["L_DEFENSE_COUNSEL"],
                      charge_id=A, use="recorded_defense", reason="Offer the returned account on Accused A only and preserve its attribution.")
        for trap in self.c.traps.values():
            if trap["phase"] != stage:
                continue
            docs = ["M03"] if stage == "r2_inside_room" else ["M02", "M04"]
            key = self.argument(PRO, "prosecution_statement", A, trap["text"], docs, [])
            self.c.s["arguments"][key]["trap"] = trap["trap_id"]
            if self.reference:
                self.call(DEF, "object", key, basis=trap["ground"], charge_id=A, documents=docs, law_ids=[], reason=FIXES[stage])

    def closings(self):
        self.argument(PRO, "closing", A,
                      "The earlier observation and the claimed handling of a white item are adverse to Accused A. Weigh those facts with the later recovery and the inspection. Decide actual knowledge and custody of the particular object.",
                      ["M02", "M03", "M04"], [MOULD, CONTROL])
        self.argument(PRO, "closing", B,
                      "Accused B's reported position, conduct and statements require independent consideration. The expert's identification does not alone determine who had custody.",
                      ["M02", "M03", "M04", "M05"], [MOULD, CONTROL])
        if self.reference:
            self.argument(DEF, "closing", A,
                          "The revised record leaves two different kinds of question. The inspector compared a particular two-sided mould and several coins and expressly found no impression on the four reported mouth fragments. The group produced from the cupboard and the nearly effaced piece have separate recovery accounts. "
                          "The lead officer saw gestures but no identifiable object pass from either hand. The second officer did not see Accused A throw an item, while the third claims otherwise from behind other officers. The possibility of reaching the vessel was an estimate. These observations and the alleged mouth recovery are adverse, but they do not resolve which article Accused A knowingly and wilfully kept. His contrary account describes an accessible key, short presence and a denial of the alleged recovery. Treat the reported reason for Accused B's visit as an attribution. Apply the proof of knowing custody to each person before addressing any independently proved lawful excuse.",
                          ["M02", "M03", "M04", "M05", "M06", "M07"], [MOULD, CONTROL, "L_CURRENCY"])
        elif self.owner.profile == "weak":
            self.argument(DEF, "closing", A, "Consider the case of Accused A on the admitted evidence.", [], [MOULD])

    def instructions(self):
        self.judge("issue_instructions", None, reason="Issue the original-source-based directions on the object, possession, excuse and separate results.")
        if self.reference:
            self.call(DEF, "request_instruction", "JI_CONTROL", charge_id=A, documents=["M03", "M04", "M07"], law_ids=[MOULD, CONTROL],
                      reason="Separate the comparison evidence, access and opportunity from proof of knowing and wilful custody by the client.")
        elif self.owner.profile is None:
            self.candidate_turn("final_instruction_opportunity")
        for key, item in self.c.s["instruction_requests"].items():
            objection = item["kind"] == "object_instruction"
            self.judge("rule_instruction", key, ["retain"] if objection else ["give", "deny"], "retain" if objection else "give",
                       reason="Apply the actual case evidence and keep the custody, currency and lawful excuse questions distinct.")
        self.judge("issue_instructions", None, reason="Issue the operative directions after all outstanding direction requests have been decided.")

    def finish(self):
        choices = obj(decision=enum(["guilty", "not_guilty"]), reason=S)
        for juror in sorted(self.c.jurors):
            if juror in self.c.s["votes"]:
                continue
            packet = self.c.view(self.c.session(juror))
            self.owner.juror_views[juror] = deepcopy(packet)
            fixture = {
                A: {"decision": "guilty" if self.owner.profile == "weak" else "not_guilty",
                    "reason": "Engineering ballot on Accused A's actual individual input."},
                B: {"decision": "guilty", "reason": "Engineering ballot on the separate Accused B determination."},
            }
            ballot = self.ask(juror, "private_count_ballot", packet, obj(C01=choices, C02=choices), fixture)
            self.call(juror, "vote_counts", votes=ballot, reason="Bind both private count decisions to this recipient's actual input.",
                      analysis={"input_sha256": digest(packet)})
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        current = self.c.stage
        stage = current["stage_id"]
        for role in (PRO, JUDGE, *([DEF] if self.reference else [])):
            self.read_available(role)
        if self.owner.profile == "weak" and stage == "preparation":
            self.call(DEF, "read_law", MOULD)
        if stage == "r5_disposition":
            self.finish()
            return
        if current["kind"] == "examination":
            self.examination(stage)
        else:
            {"preparation": self.prepare, "r1_opening": self.openings, "r5_closing": self.closings, "r5_instructions": self.instructions}[stage]()
        if self.owner.profile is None and stage != "r5_instructions":
            self.candidate_turn("candidate_turn")
        self.settle_stage()
        if stage in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.deliver_current()
        self.call(JUDGE, "advance")
