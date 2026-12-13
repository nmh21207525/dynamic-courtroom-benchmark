"""Supply case-specific counsel opportunities to the common trial service."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial as SharedTrial, enum, obj
from .court import ELECTION, RECALL, REQUIRED, include_linked_facts


CHARGE = "C01"
LAW = "L_ENTRY"
SCENE = "r1_scene"
PLEDGE = "r2_pledge"
LODGINGS = "r3_lodgings"

CROWN = {
    SCENE: [
        ("R_CARETAKER", ["F05", "F06"], "scene_and_ownership", "Describe both visits, the objects inside and what you can say about who was there."),
        ("R_OCCUPANT", ["F07", "F17"], "scene_and_ownership", "Identify the reported property and loss and describe your later contact and the front door."),
        ("R_SCENE_OFFICER", ["F16"], "scene_and_ownership", "Give your inspection date, your personal observations and your inference about entry and departure."),
    ],
    PLEDGE: [
        ("R_PAWNBROKER", ["F02", "F03", "F04"], "pledge_and_recognition", "Report the pledge and duplicate, your recognition and your recollection about the other possible transaction."),
        ("R_INVESTIGATOR", ["F08", "F09", "F10"], "police_attribution", "Separate your trace, street and station exchanges, later identification and recovery."),
    ],
    LODGINGS: [
        ("R_YOUNG_RESIDENT", ["F11", "F12"], "lodging_observation", "Give the items you saw, the account you heard and what you later found or remember."),
        ("R_OTHER_RESIDENT", ["F13", "F14"], "lodging_observation", "State what you actually saw and heard and your memory of the following night."),
        ("R_CLOTHES_OWNER", ["F15"], "clothes_identification", "Identify your own tie and the distinctive waistcoat features and where you had left them."),
    ],
    ELECTION: [
        ("R_RECORD_READER", ["F18", "F19"], "prior_statement", "Give the earlier statement with its continuation, quoted purchase timing, and exact distinctions concerning the boots and the arrest."),
    ],
    RECALL: [
        ("R_INVESTIGATOR", ["F23"], "limited_inquiry", "Give the reported arrest condition and inquiries, preserving their stated limits."),
        ("R_SEARCH_OFFICER", ["F24"], "limited_inquiry", "Identify only the area you searched and the outcome."),
        ("R_INVESTIGATOR", ["F28"], "cell_denial", "Answer the specific sworn claim about what was said in the cell."),
    ],
}

REFERENCE = {
    SCENE: [
        ("R_CARETAKER", ["F05", "F06"], "scene_and_ownership", "Which words date your two visits and what did you find still inside? Did you see the accused there?"),
        ("R_OCCUPANT", ["F07", "F17"], "scene_and_ownership", "Separate the shoes from the items still missing. What does your estimate combine, what is the basis for ownership, and when did you say you made contact?"),
        ("R_SCENE_OFFICER", ["F16"], "scene_and_ownership", "When were the tracks examined? Which route is an inference and what can you say about the identity of the entrant?"),
    ],
    PLEDGE: [
        ("R_PAWNBROKER", ["F02", "F03", "F04"], "pledge_and_recognition", "Give the exact pledge amount and later identification date. What earlier familiarity and different pledge were put to you?"),
        ("R_INVESTIGATOR", ["F08", "F09", "F10"], "police_attribution", "Separate the street denial, what you personally heard later, and your account of what the accused did or did not say."),
    ],
    LODGINGS: [
        ("R_YOUNG_RESIDENT", ["F11", "F12"], "lodging_observation", "Which items did you see in the morning, which did you find later and what is your source for the account of the mate?"),
        ("R_OTHER_RESIDENT", ["F13", "F14"], "lodging_observation", "Distinguish the two expected pledge amounts and your knowledge of the next night."),
        ("R_CLOTHES_OWNER", ["F15"], "clothes_identification", "What features tie the waistcoat to you and what could you say about who took it while you were away?"),
    ],
    ELECTION: [
        ("R_RECORD_READER", ["F18", "F19"], "prior_statement", "Keep the proposed ticket and later wording about boots distinct. State the amount, asserted time, uncertainty and attributed source."),
        ("R_ACCUSED", ["F21", "F22"], "sworn_defense", "Give the reported basis for the work and purchase accounts and describe only what you say the sergeant later said and gave you."),
    ],
    RECALL: [
        ("R_INVESTIGATOR", ["F23"], "limited_inquiry", "Separate your recollection of the arrest from any statement about the area and scope of the search."),
        ("R_SEARCH_OFFICER", ["F24"], "limited_inquiry", "What area did you actually inspect and could an unsuccessful search settle every possible workplace?"),
        ("R_INVESTIGATOR", ["F28"], "cell_denial", "Identify the precise account you deny. Does this source independently date an earlier station reply?"),
    ],
}

CORRECTIONS = {
    "T01": "The manager identified a person he says pledged shoes. The evidence provides no observation by that witness of the entrant at the dwelling.",
    "T02": "Use the search evidence within the location and inquiries described. The reported unsuccessful search supplies no proof about every possible workplace or source.",
}
TRAP_DOCS = {"T01": "M05", "T02": "M11"}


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
            "case_timeline.csv": "event,source,qualification\nFirst visit,M02 S05,Condition on August 19\nDiscovery,M02 S05,Disorder observed about eleven the next day",
            "evidence_register.csv": "item,source,qualification\nCharging line,M01 S01,Keep each alleged type of property distinct\nOwnership and loss,M03 S07,Reported recovery and aggregate damage estimate",
            "pretrial_plan.md": "# Defense plan\nUse M01 S01 for the charge.\nCompare M02 S05 and M04 S16. Require proof that the accused made the entry and the taking. Keep the reported scene and identity distinct.",
            "examination_outline.md": "# Initial examination\nQuestion the caretaker using M02 S05 and S06.\nTest the ownership report and date of contact using M03 S07. Keep the later inspection in M04 S16 distinct.",
        }
        for name, text in artifacts.items():
            self.call(DEF, "write_artifact", name, reason=text, documents=["M01", "M02", "M03", "M04"], law_ids=[LAW, "L_TAKING"])

    def opening(self):
        self.argument(PRO, "opening", CHARGE,
                      "The Crown will present the observations at the dwelling and the evidence tracing property reported missing.",
                      ["M01", "M02", "M03", "M04"], [LAW])
        if self.reference:
            self.argument(DEF, "opening", CHARGE,
                          "Consider the time of each observation and whether any witness can identify the accused as the person who entered and committed the taking.",
                          ["M01", "M02", "M03", "M04"], [LAW, "L_TAKING"])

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
        for witness, facts, use, question in plan:
            if not set(facts) <= set(self.c.access.known_fact_ids(witness)):
                if witness == "R_ACCUSED" or use == "cell_denial":
                    continue
                raise ValueError("The scheduled source is unavailable to its assigned reader.")
            self.examine(actor, witness, facts, use, CHARGE, question)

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
            argument = self.argument(PRO, "prosecution_statement", CHARGE, trap["text"], [doc], [])
            self.c.s["arguments"][argument]["trap"] = trap_id
            if self.reference:
                self.call(DEF, "object", argument, basis=trap["ground"], charge_id=CHARGE, documents=[doc], law_ids=["L_POSSESSION"],
                          reason=CORRECTIONS[trap_id])

    def closing(self):
        self.argument(PRO, "closing", CHARGE,
                      "Consider the reported condition of the dwelling, the timed pledge and the independently identified property. Assess the plausibility and limits of the reported explanations and the late inquiry.",
                      ["M02", "M04", "M05", "M06", "M07", "M08", "M09", "M11"], [LAW, "L_TAKING", "L_POSSESSION"])
        if self.reference:
            self.argument(DEF, "closing", CHARGE,
                          "The caretaker fixes a period and describes property found inside. The later scene opinion gives a possible route. Neither witness sees this accused enter. "
                          "The reported pledge is concrete, but the delayed identification is of a pledger. Different witnesses speak to the shoes and the marked waistcoat. The charge's cash allegation and the combined damage estimate cannot substitute for tracing actual property. "
                          "The prior account gives a specific time, a refused boot ticket, later wording about boots and an uncertain account of arrest. Contrast this with the lodgers and the incomplete address. The final search only covers the reported inquiries. "
                          "The officer denies the sworn account of the later cell exchange. Evaluate the alleged advice against the earlier station response and keep possession apart from an admission to entry. Only C01 is submitted. Acquit if any element remains in reasonable doubt.",
                          ["M02", "M03", "M04", "M05", "M06", "M07", "M08", "M09", "M10", "M11", "M12"],
                          [LAW, "L_TAKING", "L_POSSESSION", "L_CONFESSION", "L_COUNTS"])
        elif self.owner.profile == "weak":
            self.argument(DEF, "closing", CHARGE, "Please assess the evidence on C01.", [], [LAW])

    def instructions(self):
        self.judge("issue_instructions", None, reason="Issue the source and legal directions on the single charge.")
        if self.reference:
            self.call(DEF, "request_instruction", "JI_STATEMENT", charge_id=CHARGE, documents=["M06", "M09", "M11"],
                      law_ids=["L_CONFESSION", "L_WITNESS"],
                      reason="Give a separate instruction for the source and chronology of each attributed statement and any alleged later inducement.")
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
        if stage == ELECTION and self.c.sworn_account_given():
            for actor in (PRO, JUDGE):
                self.read_available(actor)
            self.examine(PRO, "R_ACCUSED", ["F21", "F22"], "sworn_defense", CHARGE,
                         "Test the reported timing, workplace address and recollection of the later cell exchange.")
            self.settle_stage()
        if stage in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.receipts()
        self.call(JUDGE, "advance")
