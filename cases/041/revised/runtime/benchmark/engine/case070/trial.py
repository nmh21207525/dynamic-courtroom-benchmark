"""Run 070 through the shared court, model and journal interfaces."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.access import require
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial as SharedTrial, enum, obj
from .evidence_receipts import expand_continuations, reader_key, reader_packet


COUNTS = ("C01", "C02")
PRESENTATION_QUESTION = "Give your own reported observations and preserve the qualifications in the selected passage."
SCHEDULED_PROOF = {
    "r1_foundation": (
        (PRO, "R_AUTHORITY_CLERK", ("F03",), "foundation_only", COUNTS),
        (PRO, "R_CIVIL_CLERK", ("F04",), "foundation_only", COUNTS),
        (PRO, "R_MANAGER", ("F05", "F06", "F07"), "reported_account", COUNTS),
    ),
    "r2_first_employee": (
        (PRO, "R_FIRST", ("F08", "F09", "F10"), "reported_account", ("C01",)),
        (PRO, "R_TRAVELLER", ("F11", "F12"), "reported_account", ("C01",)),
    ),
    "r3_second_employee": ((PRO, "R_SECOND", ("F13", "F14"), "reported_account", ("C02",)),),
    "r4_defense": (
        (JUDGE, "R_CLIENT", ("F18", "F19", "F20", "F21"), "reported_account", COUNTS),
        (JUDGE, "R_ORIGINAL_PARTNER", ("F22", "F23", "F24"), "reported_account", COUNTS),
        (JUDGE, "R_LATER_PARTNER", ("F25", "F26", "F27"), "reported_account", COUNTS),
        (JUDGE, "R_DISTRIBUTOR", ("F29",), "reported_account", ("C02",)),
        (JUDGE, "R_VISITOR", ("F30",), "reported_account", ("C01",)),
        (JUDGE, "R_SPOUSE", ("F31", "F32"), "reported_account", COUNTS),
    ),
}
QUESTIONS = {
    "r1_foundation": (("R_MANAGER", ("F06", "F07"), COUNTS,
        "Explain how the outside worker obtained orders and identify whose approval fixed the terms and prices."),),
    "r2_first_employee": (
        ("R_FIRST", ("F08", "F10"), ("C01",),
         "Who was offered a share, on what alleged condition, and what would have made you recommend an actual sample in good faith?"),
        ("R_TRAVELLER", ("F12",), ("C01",),
         "Separate the work and possible investment that brought you into the discussion from any terms you actually heard for the employee."),
    ),
    "r3_second_employee": (("R_SECOND", ("F13", "F14"), ("C02",),
        "Compare the proposed commission with the terms and conditions of the different meeting about securing work."),),
    "r4_crown_close": (("R_SECOND", ("F15",), ("C02",),
        "Who still had to approve the model and price? Describe the legitimate quality concern and any limits on your recollection."),),
    "r4_defense": (
        ("R_LATER_PARTNER", ("F25", "F27"), COUNTS,
         "What were the actual reasons for a different name and the recommendation, and what terms did you personally hear on either allegation?"),
        ("R_DISTRIBUTOR", ("F29",), ("C02",),
         "Distinguish your own business offer from what you observed at the particular meeting with the second employee."),
    ),
}

# A reference contention is available only if its full basis was received for that charge.
CLOSING_POINTS = {
    "F06": "The manager's account of work allocation provides context for the employee's potential influence.",
    "F07": "Final approval and prices remained with the manager. A recommendation could still draw his attention to a supplier.",
    "F08": "The first employee attributes a conditional profit share to the designer. Distinguish that account from a separate business offer to the prospective traveller.",
    "F10": "The first employee accepted that she could honestly recommend a suitable sample and wanted to help her fiancé find work.",
    "F12": "The traveller addresses business roles and capital. That account does not establish a personal benefit conditioned on securing the retailer's work.",
    "F13": "The second employee describes a commission tied to dresses bought through the distributor in one conversation.",
    "F14": "Her distinct account of securing outside work concerns a conditional share said to be payable by monthly cheque.",
    "F15": "She acknowledged a genuine workmanship concern and the manager's approval. Evaluate whether her account still establishes a prohibited condition.",
    "F24": "The original partner denies a promised profit share in the account she gives of the first employee.",
    "F25": "The later partner's account includes a plan to conceal the origin of the suggested work, which deserves consideration without assuming a private reward.",
    "F27": "The later partner recounts a request for a recommendation without an offer she heard, and limits her account of the second employee to her own knowledge.",
    "F29": "The distributor's observations address his particular visit. They do not disprove a statement at another meeting.",
    "F31": "The spouse's account of the second employee begins only after his arrival. He does not speak for the earlier part of that meeting.",
}


def active_counts(court):
    return tuple(count for count in COUNTS if count not in court.view(court.session(JUDGE))["directed_counts"])


class Trial(SharedTrial):
    def reader(self, packet):
        from ..case_service_v1.access import disclosed_selection
        context = reader_packet(packet, self.c.rules["continuation_groups"])
        reply = super().reader(context)
        return {"fact_ids": disclosed_selection(context, reply["fact_ids"])}

    def judge(self, action, target, choices=None, decision=None, reason="Apply the applicable rule to the actual scoped material."):
        if action == "rule_motion":
            from .engine import count_ruling
            offers = self.c.s["offers"]
            ruling = count_ruling(self.c.s["motions"][target]["target"], offers,
                                 {key: row["decision"] for key, row in offers.items()})
            return super().judge(action, target, [ruling], ruling, (
                "At Crown rest the admitted substantive proof supports leaving this allegation to the jury."
                if ruling == "deny" else
                "At Crown rest no admitted substantive evidence from the relevant Crown witness supplies the alleged conditional offer or agreement for this count."
            ))
        if action == "rule_argument":
            argument = self.c.s["arguments"][target]
            if "M02" in argument["documents"]:
                return super().judge(action, target, ["exclude"], "exclude",
                                     "The authorization and affidavit production record supplies no merits proof.")
        if action == "rule_instruction":
            request = self.c.s["instruction_requests"][target]
            if request["kind"] == "object_instruction" and request["instruction_id"] in self.c.rules["required_directions"]:
                return super().judge(action, target, ["retain"], "retain",
                                     "Retain the accurate historical elements and purpose limitation.")
        return super().judge(action, target, choices, decision, reason)

    def receipts(self):
        stage = self.c.stage["stage_id"]
        for record in self.c.jury_arguments():
            key = record["argument_id"]
            if self.c.s["arguments"][key]["stage"] != stage:
                continue
            for seat in sorted(self.c.jurors):
                packet = dict(argument_id=key, view=self.c.view(self.c.session(seat)))
                self.ask(seat, "argument_receipt", packet, obj(argument_id=enum([key])), dict(argument_id=key))
                self.call(seat, "acknowledge_argument", key, reason="Receive this actual argument or correction.",
                          analysis=dict(input_sha256=digest(packet)))

    def take_evidence(self, actor, witness, facts, use, counts, question):
        eligible = [count for count in counts if count in active_counts(self.c)]
        if not eligible:
            return
        first, *others = eligible
        self.settle()
        offer_id = self.examine(actor, witness, list(facts), use, first, question)
        if offer_id:
            offered = self.c.s["offers"][offer_id]
            for count in others:
                self.call(actor, "offer_exhibit", exam_id=offered["exam_id"], documents=offered["documents"],
                          fact_ids=offered["fact_ids"], use=use, charge_id=count,
                          reason="Tender the actual returned material for the identified purpose on this charge.")

    def present(self, stage):
        available = {row["role_id"] for row in self.c.view(self.c.session(JUDGE))["witness_catalog"]}
        for actor, witness, facts, use, counts in SCHEDULED_PROOF.get(stage, ()):
            if witness in available:
                self.take_evidence(actor, witness, facts, use, counts, PRESENTATION_QUESTION)

    def reference_questions(self, stage):
        for witness, facts, counts, question in QUESTIONS.get(stage, ()):
            self.take_evidence(DEF, witness, facts, "reported_account", counts, question)

    def election(self):
        if not active_counts(self.c):
            return
        role = "R_CLIENT"
        packet = dict(role_id=role, stage=self.c.stage["stage_id"], counts=list(active_counts(self.c)),
                      notice="This is a voluntary choice. You may choose whether to testify and whether to apply to call your spouse about joint business conversations. No private communications may be disclosed by compulsion.")
        answer = self.ask(role, "voluntary_election", packet,
                          obj(decision=enum(["testify", "decline"]), spouse_application=enum(["apply", "decline"])),
                          dict(decision="testify" if self.reference else "decline",
                               spouse_application="apply" if self.reference else "decline"))
        self.c.authorized_election = answer
        try:
            self.call(DEF, "elect_testimony", decision=answer["decision"],
                      analysis=dict(spouse_application=answer["spouse_application"]),
                      reason="Record the confirmed voluntary choices.")
        finally:
            self.c.authorized_election = None

    def rest(self):
        from .engine import crown_support
        offers = self.c.s["offers"]
        decisions = {key: row["decision"] for key, row in offers.items()}
        motions = self.c.s["motions"].values()
        actor = DEF if self.reference else JUDGE
        for count in COUNTS:
            target = f"MO_NO_CASE_{count}"
            if any(row["target"] == target for row in motions):
                continue
            if self.reference or not crown_support(count, offers, decisions):
                self.call(actor, "file_motion", target, documents=["M01"], law_ids=["L_INDUCEMENT", "L_NO_CASE"],
                          reason=f"Determine from the Crown proof actually admitted whether {count} can be left to the jury.")
        self.settle()

    def submissions(self, kind):
        for count in active_counts(self.c):
            if kind == "opening":
                self.argument(PRO, kind, count, "The Crown will present the alleged terms and the employee's responsibilities.",
                              ["M01"], ["L_INDUCEMENT"])
                if self.reference:
                    self.argument(DEF, kind, count, "Test the actual alleged benefit, its condition and its connection to this employee's responsibilities.",
                                  ["M01"], ["L_INDUCEMENT"])
                continue
            entries = [entry for entry in self.c.jury_evidence() if entry["charge_id"] == count
                       and entry["use"] == "reported_account"]
            cited = {entry["fact"]["fact_id"] for entry in entries if entry["fact"]["fact_id"] in CLOSING_POINTS}
            docs = sorted({doc for fact in cited for doc in self.c.access.facts[fact]["doc_ids"]})
            body = " ".join(CLOSING_POINTS[key] for key in sorted(cited))
            self.argument(PRO, kind, count,
                          "Apply the statute to the permitted evidence on this allegation and decide whether it proves the actual condition.",
                          docs, ["L_INDUCEMENT"])
            if self.owner.profile is not None:
                self.argument(DEF, kind, count, (body + " Decide the actual alleged terms under the Crown's burden.")
                              if self.reference else "Consider the evidence on this charge.",
                              docs if self.reference else [], ["L_INDUCEMENT"] if self.reference else [])

    def directions(self):
        if self.reference:
            for target, docs in (("JI_FIRST", ["M04", "M05"]), ("JI_SECOND", ["M06", "M07"]), ("JI_SCOPE", [])):
                available = set(self.c.access.state["read"][DEF])
                self.call(DEF, "request_instruction", target, documents=[doc for doc in docs if doc in available],
                          law_ids=["L_INDUCEMENT", "L_BURDEN"],
                          reason="Give the relevant direction on the actual allegations and limits of the admitted record.")
        for key, row in self.c.s["instruction_requests"].items():
            if row["decision"] is not None:
                continue
            if row["kind"] == "object_instruction":
                self.judge("rule_instruction", key, ["retain"], "retain")
            else:
                self.judge("rule_instruction", key, ["give", "deny"], "give")
        self.judge("issue_instructions", None, reason="Issue the operative directions separately for each allegation.")

    def ballots(self):
        live = active_counts(self.c)
        choices = {count: ["guilty", "not_guilty"] if count in live else ["not_guilty"] for count in COUNTS}
        schema = obj(**{count: obj(decision=enum(allowed), reason=S) for count, allowed in choices.items()})
        for seat in sorted(self.c.jurors):
            packet = self.c.view(self.c.session(seat))
            self.owner.juror_views[seat] = deepcopy(packet)
            fixture = {count: dict(decision="not_guilty" if self.reference or count not in live else "guilty",
                                   reason=("Following the direction to record an acquittal." if count not in live
                                           else "Offline fixture response to the attributed record.")) for count in COUNTS}
            votes = self.ask(seat, "private_count_ballot", packet, schema, fixture)
            self.call(seat, "vote_counts", reason="Record a private response for each allegation.",
                      votes=votes, analysis=dict(input_sha256=digest(packet)))
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        stage, kind = self.c.stage["stage_id"], self.c.stage["kind"]
        for role in (PRO, JUDGE, *((DEF,) if self.reference else ())):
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
        if self.owner.profile is None and (active_counts(self.c) or kind == "instructions"):
            self.candidate_turn()
        if kind == "ruling":
            self.rest()
        self.settle()
        if kind == "instructions":
            self.directions()
        self.receipts()
        if stage in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.call(JUDGE, "advance")
