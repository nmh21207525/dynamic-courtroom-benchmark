"""Run the four recorded evidentiary phases through the common entry."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.access import require
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial, enum, obj
from .evidence_receipts import reader_packet


COUNT = "C01"
COURT_ONLY_DOCUMENTS = {"M09", "M14", "M15"}
PRESENTATION_QUESTION = "State the selected original observations or attributed answers within the reader's limits."
PRESENTATIONS = {
    "r1_transaction": ((PRO, "R_BUYER", ("F22", "F07", "F28", "F33")),
                       (PRO, "R_BUYER_SPOUSE", ("F29",))),
    "r2_foundation": ((PRO, "R_STATE_JEWELER", ("F44", "F57", "F30", "F58")),
                      (PRO, "R_OBSERVER", ("F24", "F31")),
                      (PRO, "R_PROFESSOR", ("F15", "F16", "F17", "F18"))),
    "r3_defense": ((JUDGE, "R_SELLER", ("F45", "F51", "F25", "F38", "F59", "F32", "F26")),
                    (JUDGE, "R_SELLER_SPOUSE", ("F27",)),
                    (JUDGE, "R_DEFENSE_JEWELER", ("F39", "F40", "F41"))),
    "r4_rebuttal": ((PRO, "R_PROFESSOR", ("F09",)),
                    (PRO, "R_BUYER_SPOUSE", ("F10", "F11"))),
}
REFERENCE_EXAMS = {
    "r1_transaction": (("R_BUYER", ("F22", "F28"), "Separate what he said before the cash sale from how you identified the sign."),
                       ("R_BUYER_SPOUSE", ("F29",), "Specify when you had the handbill and how much you read in the store.")),
    "r2_foundation": (("R_STATE_JEWELER", ("F57", "F58"), "Separate the straight mark, the inspection and chemical tests you did not perform."),
                      ("R_PROFESSOR", ("F15", "F16", "F17"), "Identify both marks and distinguish microscopy from an unavailable comparison."),
                      ("R_OBSERVER", ("F35", "F36"), "Identify the exhibited title and your limit on comparing any language.")),
    "r3_defense": (("R_SELLER", ("F45", "F59", "F32"), "Compare the sign names, dating and the later certificate testimony."),
                   ("R_SELLER_SPOUSE", ("F27",), "Distinguish what you heard about an imitation from the alleged use of the circular.")),
    "r4_rebuttal": (("R_PROFESSOR", ("F09",), "Distinguish your impression about commercial value from an actual sale."),
                    ("R_BUYER_SPOUSE", ("F10", "F11"), "Identify the sign you did observe and what you did not recognize.")),
}
OPENINGS = {
    PRO: "The State alleges a false transaction and three representations. The indictment supplies the allegations for C01.",
    DEF: "Require proof of the buyer's actual decision and transfer. Distinguish the asserted genuine stone from the separate claims about the circular.",
}
class FourRoundTrial(Trial):
    def reader(self, packet):
        from ..case_service_v1.access import disclosed_selection
        context = reader_packet(packet, self.c.rules["joined_passages"])
        reply = super().reader(context)
        return {"fact_ids": disclosed_selection(context, reply["fact_ids"])}

    def judge(self, action, target, choices=None, decision=None, reason="Apply the present proof and source scope."):
        if action == "rule_evidence":
            row = self.c.s["offers"][target]
            facts = set(row["fact_ids"])
            if row.get("documentary_id") == "LETTER_AND_AFFIDAVIT" or facts & {"F35", "F36"}:
                choices, decision = ["excluded"], "excluded"
                reason = "The published record supplies only a limited foundation inquiry or an unproduced private writing."
            elif row.get("documentary_id") == "S2" or facts & {"F22", "F16"}:
                choices, decision = ["admitted"], "admitted"
                reason = "Admit the authenticated reproduction or sourced direct account within its actual purpose."
        elif action == "rule_objection":
            objection = self.c.s["objections"][target]
            addressed = objection["target"]
            offer = self.c.s["offers"].get(addressed, self.c.s["exams"].get(addressed, {}))
            if offer.get("documentary_id") == "S2" or set(offer.get("fact_ids", [])) & {"F22", "F16"}:
                choices, decision = ["overruled"], "overruled"
                reason = "The actual direct testimony or recorded reproduction provides the relevant basis within its limited use."
            elif offer.get("documentary_id") == "LETTER_AND_AFFIDAVIT":
                choices, decision = ["sustained"], "sustained"
                reason = "The letter and affidavit have no demonstrated basis for the requested merits use."
        elif action == "rule_motion":
            requested = self.c.s["motions"][target]["target"]
            if requested in {"MO_FIRST_REST", "MO_FINAL_REST"}:
                routes = self.c.require_rest_proof()
                choices, decision = ["deny"], "deny"
                record = "At the State's rest" if requested == "MO_FIRST_REST" else "On the whole admitted record"
                basis = ("the direct sale account" if "direct_sale_account" in routes else
                         "the combined display, inducement and purchase accounts")
                reason = (f"{record}, {basis} and the admitted identification evidence support submitting the charge. "
                          "Intent, reliance and weight remain for the fact finder.")
            elif requested == "MO_BOOK_SCOPE":
                choices, decision = ["deny", "grant_limited"], "grant_limited"
                reason = "The identified printed comparator can be considered for the court's textual foundation review only."
        elif action == "rule_argument":
            argument = self.c.s["arguments"][target]
            if argument["kind"] == "closing" and set(argument["documents"]) & COURT_ONLY_DOCUMENTS:
                choices, decision = ["exclude"], "exclude"
                reason = "The court-only proffer cannot supply a premise in a jury closing."
        elif action == "rule_instruction" and self.c.s["instruction_requests"][target]["kind"] == "object_instruction":
            choices, decision = ["retain"], "retain"
        return super().judge(action, target, choices, decision, reason)

    def receive_arguments(self):
        current_stage = self.c.stage["stage_id"]
        for argument in self.c.jury_arguments():
            key = argument["argument_id"]
            if self.c.s["arguments"][key]["stage"] != current_stage:
                continue
            for role in sorted(self.c.jurors):
                packet = dict(argument_id=key, view=self.c.view(self.c.session(role)))
                self.ask(role, "argument_receipt", packet, obj(argument_id=enum([key])), dict(argument_id=key))
                self.call(role, "acknowledge_argument", key, reason="Record receipt of the submitted argument or correction.",
                          analysis=dict(input_sha256=digest(packet)))

    def election(self):
        packet = dict(role_id="R_SELLER", stage="r3_choice", choices=["testify", "decline"],
                      notice="Record your own voluntary choice. A decline supplies no adverse inference.")
        reply = self.ask("R_SELLER", "voluntary_election", packet, obj(decision=enum(packet["choices"])),
                         dict(decision="testify" if self.reference else "decline"))
        self.c.authorized_election = reply["decision"]
        try:
            self.call(DEF, "elect_testimony", decision=reply["decision"], reason="Record the seller's voluntary choice.")
        finally:
            self.c.authorized_election = None

    def present(self, stage):
        for party, witness, facts in PRESENTATIONS.get(stage, ()):
            if witness != "R_SELLER" or self.c.s["defendant_elected"]:
                self.examine(party, witness, list(facts), "reported_account", COUNT, PRESENTATION_QUESTION)
                self.settle()

    def merits_facts(self):
        return {row["fact"]["fact_id"] for row in self.c.jury_evidence()
                if row["charge_id"] == COUNT and row["use"] == "reported_account"}

    def prosecution_closing(self):
        facts = self.merits_facts()
        sections = []
        documents = []
        if "F22" in facts:
            sections.append("The buyer describes what the seller said before the sale and the cash he paid.")
            documents.append("M04")
        elif {"F28", "F29"} <= facts:
            sections.append("Compare why the buyer entered with the accompanying witness's account of the display and purchase.")
            documents.extend(("M04", "M05"))
        if "F30" in facts:
            sections.append("The State jeweler gave his opinion that the exhibit was artificial glass.")
            documents.append("M06")
        elif {"F57", "F58"} <= facts:
            sections.append("The State jeweler recognized the straight mark and described glass without having performed a chemical test.")
            documents.append("M06")
        if "F16" in facts:
            sections.append("The professor gave his identification opinion and confirmed a microscopic examination.")
            documents.append("M08")
        elif "F18" in facts:
            sections.append("The professor described an artificial preparation and did not identify its chemical composition.")
            documents.append("M08")
        if "F09" in facts:
            sections.append("The professor's estimate remains qualified by his lack of personal sales.")
            documents.append("M16")
        sections.append("Weigh the admitted accounts and determine whether the State proved reliance and intent beyond a reasonable doubt.")
        self.argument(PRO, "closing", COUNT, " ".join(sections), documents, ["L_FALSE_PRETENSE"])

    def reference_closing(self):
        facts = self.merits_facts()
        sections, documents = [], []
        supported_points = (
            ("F22", "M04", "The buyer reports that he paid his own money and that the seller called the stone Kunzite before the sale."),
            ("F28", "M04", "The advertising explains the buyer's purpose in entering. He could not identify the shown sign with certainty."),
            ("F29", "M05", "The accompanying witness read only part of the circular. Examine whether the writing induced the transfer."),
            ("F30", "M06", "The State jeweler's glass opinion addresses the object and should be weighed within the limits of his inspection."),
            ("F16", "M08", "The professor's confirmed microscopic work bears on identity. Consider intent and inducement separately."),
            ("F27", "M12", "The seller's spouse remembers an explicit disclosure of imitation. Weigh that account independently."),
            ("F09", "M16", "The professor gave an estimate of value and acknowledged that he had never sold the mineral."),
        )
        for fact, doc, sentence in supported_points:
            if fact in facts:
                sections.append(sentence)
                documents.append(doc)
        if "F30" not in facts and {"F57", "F58"} <= facts:
            sections.append("The jeweler recognized the straight mark and called the article glass. His opinion involved no chemical test.")
            documents.append("M06")
        if "F16" not in facts and "F18" in facts:
            sections.append("The professor described an artificial preparation and disclaimed knowledge of its chemical composition.")
            documents.append("M08")
        if {"F10", "F11"} <= facts:
            sections.append("On recall, the accompanying witness described the display and could not identify the sign shown to her.")
            documents.append("M17")
        sections.append("Apply reasonable doubt to the proof of a materially false pretense, knowledge, intent and an induced transfer.")
        self.argument(DEF, "closing", COUNT, " ".join(sections), list(dict.fromkeys(documents)), ["L_BURDEN"])

    def reference_work(self, stage):
        for witness, facts, question in REFERENCE_EXAMS.get(stage, ()):
            if witness != "R_SELLER" or self.c.s["defendant_elected"]:
                use = "foundation_only" if facts == ("F35", "F36") else "credibility"
                self.examine(DEF, witness, list(facts), use, COUNT, question)
                self.settle()

    def ballot(self):
        for role in sorted(self.c.jurors):
            packet = self.c.view(self.c.session(role))
            self.owner.juror_views[role] = deepcopy(packet)
            schema = obj(C01=obj(decision=enum(["guilty", "not_guilty"]), reason=S))
            fixture = {COUNT: dict(decision="not_guilty" if self.reference else "guilty",
                                  reason="Controlled offline ballot for the stated proof and directions.")}
            outcome = self.ask(role, "private_count_ballot", packet, schema, fixture)
            self.call(role, "vote_counts", reason="Record the private response on the actual received record.",
                      votes=outcome, analysis={"input_sha256": digest(packet)})
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        court = self.c
        stage, kind = court.stage["stage_id"], court.stage["kind"]
        for role in (PRO, JUDGE):
            self.read_available(role)
        profile = self.owner.profile
        if profile is not None:
            self.read_available(DEF)
        if stage == "r3_choice":
            self.election()
        if stage == "r4_ballots":
            self.ballot()
            return

        self.present(stage)
        if self.reference:
            self.reference_work(stage)
        if stage == "r1_opening":
            self.argument(PRO, "opening", COUNT, OPENINGS[PRO], ["M01"], ["L_FALSE_PRETENSE"])
            if profile is not None:
                self.argument(DEF, "opening", COUNT, OPENINGS[DEF] if self.reference else "The State bears the burden.",
                              ["M01"] if self.reference else [], ["L_BURDEN"])
        if stage == "r2_foundation":
            offered = self.call(PRO, "tender_documentary", "LETTER_AND_AFFIDAVIT", charge_id=COUNT,
                                reason="Raise the recorded proposal to offer the detached writings, subject to foundation.",
                                documents=["M07", "M09"])
            if self.reference:
                self.call(DEF, "object", offered["offer_id"], basis="O_FOUNDATION", charge_id=COUNT,
                          reason="The observer did not examine the book and the detached writings are unverified.",
                          documents=["M07", "M09"], law_ids=["L_EXCEPTION"])
        if stage == "r2_state_rest":
            self.call(PRO, "tender_documentary", "S2", charge_id=COUNT, documents=["M02", "M10"],
                      reason="Read the admitted S.2 reproduction within its documented source and purpose.")
            self.settle()
            if self.reference:
                self.call(DEF, "file_motion", "MO_FIRST_REST", charge_id=COUNT, documents=["M02", "M04", "M10"],
                          law_ids=["L_FALSE_PRETENSE"],
                          reason="Test the evidence of inducement on the circular theory at the first State rest. Preserve the separate oral theory.")
        if stage == "r3_defense" and self.reference:
            self.call(DEF, "file_motion", "MO_BOOK_SCOPE", charge_id=COUNT, documents=["M14", "M15"],
                      law_ids=["L_FALSE_PRETENSE"],
                      reason="Consider the identified 1913 page for the proposed comparison in assessing the publication foundation.")
        if kind == "closing":
            self.prosecution_closing()
            if self.reference:
                self.reference_closing()
            elif profile is not None:
                self.argument(DEF, "closing", COUNT, "Apply reasonable doubt.", [], ["L_BURDEN"])
        if stage == "r4_directions" and self.reference:
            self.call(DEF, "request_instruction", "JI_THEORIES", charge_id=COUNT,
                      documents=["M04", "M05", "M16", "M17"], law_ids=["L_FALSE_PRETENSE", "L_BURDEN"],
                      reason="Give the separate theory and inducement direction, with the governing burden on the actual record.")
        if profile is None and stage != "r3_choice":
            self.candidate_turn()
        self.settle()
        if kind == "instructions":
            for key, row in court.s["instruction_requests"].items():
                if row["decision"] is None:
                    objection = row["kind"] == "object_instruction"
                    self.judge("rule_instruction", key, ["withdraw", "retain"] if objection else ["give", "deny"],
                               "retain" if objection else "give")
            self.judge("issue_instructions", None, reason="Issue the applicable burden and source directions in open court.")
        self.receive_arguments()
        if stage in court.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.call(JUDGE, "advance")
