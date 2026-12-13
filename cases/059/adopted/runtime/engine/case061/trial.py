"""Normal source service, recipient deliveries and two development paths."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.access import require
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial, enum, obj
from .court import COUNT, DIRECTED, FINAL_CLOSE, STATE_CLOSE, did, fid


STATE_QUESTIONS = {
    "r1_records": (
        ("R_CLERK", ("P05",), "office_foundation", "When did you receive the oath and where did it come from?"),
        ("R_CLERK", ("P08",), "return_foundation", "Which two records were already filed before the recount?"),
        ("R_CLERK", ("P18",), "office_foundation", "How many appointment records were filed, and how did they differ?"),
        ("R_COUNTY_CHAIR", ("P58",), "office_foundation", "Who signed the change and what can you say about how it came about?"),
    ),
    "r1_tally": (
        ("R_TALLY_A", ("P16",), "readout_method", "Where was the reader relative to you, what could you hear, and in what order were names called?"),
        ("R_TALLY_B", ("P17",), "readout_method", "What happened when you and the other clerk disagreed?"),
    ),
    "r2_state_inquiry": (
        ("R_INSPECTOR", ("P23", "P24"), "personal_calls", "Describe the opportunity you say you had, what you saw or heard called, and your actual estimate."),
        ("R_INSPECTOR", ("P46",), "attributed_words", "What happened outside at the break you described around two hundred, and whom did you hear say what?"),
        ("R_INSPECTOR", ("P62", "P47"), "reported_exchange", "Who was within hearing at the tavern, and what do you say you heard someone say?"),
    ),
    "r2_rebuttal": (
        ("R_MUNICIPAL", ("P51", "P52"), "custody", "When did you next see the box, and what do you say you did or did not do?"),
        ("R_RECOUNT_INSPECTOR", ("P35",), "custody", "What did you inspect, and what could you tell about the condition of the box?"),
        ("R_RECOUNT_OBSERVER", ("P36",), "custody", "Did you count the unused papers or infer their number?"),
    ),
}

REFERENCE_QUESTIONS = {
    "r1_records": (
        ("R_CLERK", ("P05", "P18"), "office_foundation", "What does the late filing establish about the oath and the distinct appointment records?"),
        ("R_CLERK", ("P08",), "return_foundation", "Can you distinguish the records received before the recount from the recount record?"),
    ),
    "r1_tally": (
        ("R_TALLY_A", ("P16",), "readout_method", "What could you hear from across the table and which side of the inspector was the reader on?"),
        ("R_TALLY_B", ("P17",), "readout_method", "What exactly did you request when you tallied a reading differently?"),
    ),
    "r2_state_inquiry": (
        ("R_INSPECTOR", ("P23", "P24"), "personal_calls", "What exactly did you claim to see, in what interval, and how does the alleged shift differ from the change in the spread?"),
        ("R_INSPECTOR", ("P25",), "estimate_limit", "What count can you be sure of, and did you mark it as you went?"),
        ("R_INSPECTOR", ("P26",), "viewpoint", "From where and during what part of the reading could you check the marks?"),
        ("R_INSPECTOR", ("P40",), "checking_error", "What separate task did you overlook initially?"),
        ("R_INSPECTOR", ("P66",), "break_timing", "Did the members stay inside at the earlier break?"),
    ),
    "r2_defense_proof": (
        ("R_DRAFTER", ("P29",), "written_foundation", "What did you observe when you compared the two actual sworn writings?"),
        ("R_ACCUSED", ("P22",), "office_service", "What was your role on the board?"),
        ("R_ACCUSED", ("P27",), "readout_method", "Show in words how you handled the open ballot and passed it to the inspector. What happened when the clerks disagreed?"),
        ("R_ACCUSED", ("P28",), "denial", "What is your answer to the ordinary and intentional misreadings alleged?"),
        ("R_ACCUSED", ("P34",), "return_foundation", "Did you sign the original report and did you prepare it?"),
        ("R_ACCUSED", ("P43",), "denial", "What do you recall about any talk of money or dropping names?"),
        ("R_ACCUSED", ("P44",), "custody", "What was put in the box and what became of the keys?"),
        ("R_ACCUSED", ("P41",), "illustrative_layout", "Where did the four members sit, in relation to the box and the inspector? What could the blank sample illustrate?"),
        ("R_TAVERN_DENIAL", ("P42",), "denial", "What do you say about the exchange recounted by the inspector?"),
        ("R_TAVERN_OBSERVER", ("P50",), "limited_observation", "Who did you see near the others, and what part of the evening could you observe?"),
        ("R_DEPUTY", ("P45",), "custody", "Who delivered the keys and at what time to the best of your recollection?"),
        ("R_DEPUTY", ("P67",), "custody_context", "Approximately when was the count concluded, and what did you say about the day following the canvass?"),
    ),
    "r2_rebuttal": (
        ("R_MUNICIPAL", ("P52",), "custody", "What contact do you deny having with the ballots after the closure?"),
        ("R_RECOUNT_INSPECTOR", ("P35",), "custody", "How much of the condition of the box did you actually check?"),
        ("R_MUNICIPAL", ("P65",), "reported_margin", "What figure did you give in answer to counsel's question about the recount difference?"),
    ),
}


def scoped_reply(court, packet, reply):
    returned = reply["fact_ids"]
    available = [r["fact_id"] for r in packet["knowledge"]]
    require(len(set(returned)) == len(returned) and set(returned) <= set(available),
            "The witness selected information outside the actual question.")
    partial = set()
    for group in court.rules["qualified_groups"]:
        if set(group) & set(returned) and not set(group) <= set(returned):
            partial.update(group)
    return {"fact_ids": [f for f in available if f in returned and f not in partial]}


class DistrictTrial(Trial):
    def received(self, role, tag, packet, schema, fixture):
        index = len(self.owner.model_requests)
        expected, expected_schema = deepcopy(packet), deepcopy(schema)
        reply = self.ask(role, tag, packet, schema, fixture)
        (actual,) = self.owner.model_requests[index:]
        require((actual["role"], actual["tag"], actual["context"], actual["schema"], actual["accepted_response"])
                == (role, tag, expected, expected_schema, reply), "The callback reply or its actual inputs differ.")
        return reply, index

    def reader(self, packet):
        fixture = {"fact_ids": [row["fact_id"] for row in packet["knowledge"]]}
        reply, index = self.received(packet["role_id"], "source_reader", packet, obj(fact_ids=dict(type="array", items=S)), fixture)
        self.c.reader_index = index
        return scoped_reply(self.c, packet, reply)

    def acknowledge(self, role, tag, action, target, packet, schema, fixture):
        reply, index = self.received(role, tag, packet, schema, fixture)
        self.c.callback = (index, self.owner.model_requests[index])
        try:
            return self.call(role, action, target, analysis={"input_sha256": digest(packet)}, **reply)
        finally:
            self.c.callback = None

    def judge(self, action, target=None, choices=None, decision=None, reason="Decide the actual application on its received support."):
        self.read_available(JUDGE)
        packet = self.c.judicial_packet(action, target)
        # Use the actual normal read results as the delivery source for every
        # attachment. The court independently expects the underlying bytes.
        packet["documents"] = [{k: self.documents[JUDGE][row["doc_id"]][k] for k in row} for row in packet["documents"]]
        packet["law"] = [{k: self.laws[JUDGE][row["legal_id"]][k] for k in row} for row in packet["law"]]
        schema, fixture = obj(reason=S), dict(reason=reason)
        if choices is not None:
            schema, fixture = obj(reason=S, decision=enum(choices)), dict(reason=reason, decision=decision)
        return self.acknowledge(JUDGE, action, action, target, packet, schema, fixture)

    def settle(self):
        court = self.c
        for key, row in list(court.s["objections"].items()):
            if row["status"] == "pending":
                self.judge("rule_objection", key, ("sustained", "overruled"), "overruled",
                           "Resolve the specific objection on the current offer or statement and its permitted use.")
        for key, row in list(court.s["clarifications"].items()):
            if row["answer"] is None:
                self.judge("answer_clarification", key, reason="Consult the charged language and each current admission purpose. Preserve dates, speakers and limits of observation.")
        if "rule_evidence" in court.allowed(JUDGE):
            for key, row in list(court.s["offers"].items()):
                if row["decision"] is None:
                    struck = court.s["exams"][row["exam_id"]].get("struck", False)
                    choices = ("excluded",) if struck else ("admitted", "excluded")
                    self.judge("rule_evidence", key, choices, choices[0], "Use the actual foundation and the defined evidentiary scope.")
        if "rule_motion" in court.allowed(JUDGE):
            for key, row in list(court.s["motions"].items()):
                if row["decision"] is None:
                    options = court.motion_options(key)
                    messages = {
                        "M061_FACE": "The statutory official-capacity branch and its alleged acts are facially specified. This rules only on pleading.",
                        "M061_OFFICE": "Separate filing, execution and actual service. The office record is limited to its foundation purpose.",
                        "M061_RETURN": "Limit the records to aggregation and civil result. Resolve attributed conduct on separately admitted proof.",
                        DIRECTED: "Apply the offense and the readout duty to the closed State proof. Keep credibility choices for any properly supported jury issue.",
                    }
                    self.judge("rule_motion", key, options, options[0], messages[row["target"]])
        for key, row in list(court.s["arguments"].items()):
            if row["decision"] is None:
                self.judge("rule_argument", key, ("deliver", "exclude"), "deliver", "Review the actual words and attached sources as advocacy, separate from evidence.")

    def examine_topic(self, role, witness, codes, use, question):
        facts = [fid(code) for code in codes]
        docs = sorted({d for f in facts for d in self.c.access.facts[f]["doc_ids"]})
        for attempt in range(2):
            response = self.call(role, "examine", witness, fact_ids=facts, documents=docs, law_ids=[],
                                 reason=question if not attempt else "Please address the recorded question more narrowly. " + question)
            if response["facts"]:
                ids = [row["fact_id"] for row in response["facts"]]
                laws = ["L061_COUNT"] if use in {"readout_method", "viewpoint", "illustrative_layout"} else []
                self.call(role, "offer_exhibit", exam_id=response["exam_id"], fact_ids=ids, documents=docs, law_ids=laws,
                          use=use, charge_id=COUNT, reason="Present this actual answer for its identified scope on the count.")
                return

    def present(self, role, number):
        doc = did(number)
        row = self.c.access.docs[doc]
        exam_id = next((k for k, exam in self.c.s["exams"].items() if not exam.get("struck") and
                        set(exam["fact_ids"]) & set(row["foundation_fact_ids"])), None)
        if exam_id is None:
            return
        exam = self.c.s["exams"][exam_id]
        docs = list(dict.fromkeys([doc, *exam["documents"]]))
        self.call(role, "offer_document", doc, fact_ids=row["document_fact_ids"], exam_id=exam_id,
                  use=row["exhibit_use"], charge_id=COUNT, documents=docs, law_ids=[],
                  reason="Present the complete available original selection and the actual corresponding foundation.")

    def motion(self, key, reason, docs=None):
        rule = self.c.motion_rules[key]
        self.call(DEF, "file_motion", key, reason=reason, charge_id=COUNT,
                  documents=rule["requires_read"] if docs is None else docs, law_ids=rule["legal_ids"])

    def filing(self, role, kind, text, fact_ids=(), docs=(), laws=()):
        self.call(role, kind, charge_id=COUNT, reason=text, fact_ids=list(fact_ids), documents=list(docs), law_ids=list(laws))

    def preparation(self):
        self.call(DEF, "read_document", did(1))
        self.call(DEF, "read_law", "L061_OFFENSE")
        if not self.reference:
            return
        rows = {
            "case_timeline.csv": "phase,source,analysis\nElection alleged 1944-11-07,D061001,Indictment date as pleaded\n",
            "evidence_register.csv": "document,kind,scope\nD061001,indictment,alleged conduct only\n",
            "pretrial_plan.md": "# Pleading and proof\n\nIdentify the official-duty branch alleged by D061001 and L061_OFFENSE. Test the act and intent separately.",
            "examination_outline.md": "# Planned source checks\n\nAsk when official filings were received and distinguish what each examiner could actually see. Compare the timing and purposes when the records are offered.",
        }
        for name, description in rows.items():
            self.call(DEF, "write_artifact", name, reason=description, documents=[did(1)], law_ids=["L061_OFFENSE"])

    def proof(self, stage):
        for row in STATE_QUESTIONS.get(stage, ()):
            self.examine_topic(PRO, *row)
        if stage == "r1_records":
            for number in range(2, 10):
                self.present(PRO, number)
        if self.reference:
            if stage == "r2_defense_proof":
                self.call(DEF, "elect_testimony", reason="Use A01's voluntary testimony in the defense evidence window.", decision="testify")
                for number in (17, 18):
                    self.call(DEF, "request_discovery", did(number))
                self.read_available(DEF)
            for row in REFERENCE_QUESTIONS.get(stage, ()):
                self.examine_topic(DEF, *row)
            if stage == "r2_defense_proof":
                for number in (17, 18, 21):
                    self.present(DEF, number)

    def opening(self):
        state = "The State will offer official records and testimony about the count. Their permitted uses and the criminal elements will be addressed separately."
        self.filing(PRO, "opening", state, docs=(did(1),), laws=("L061_OFFENSE", "L061_COUNT"))
        if self.reference:
            self.filing(DEF, "opening", "C01 alleges a knowing and fraudulent call by the election judge. The inspector's checking duty presents a separate issue. Require proof of both the actual announcement and intent.",
                        docs=(did(1),), laws=("L061_OFFENSE", "L061_COUNT"))
        elif self.owner.profile is not None:
            self.filing(DEF, "opening", "The State has the burden on the charged act.")

    def closing(self, role):
        admitted = self.c.jury_evidence()
        available = {r["fact"]["fact_id"] for r in admitted}
        if role == PRO:
            choices = ["P57", "P07", "P10", "P11", "P23", "P24", "P46"]
            paragraphs = ["Decide the statutory official act on the admitted proof under the State's burden."]
            if {fid("P23"), fid("P24")} <= available:
                paragraphs.append("The inspector described hearing and seeing specific calls at the count. We ask you to weigh the actual opportunity and limits of his estimates.")
            if {fid("P10"), fid("P11")} <= available:
                paragraphs.append("The original and recount returns differ. Their totals address the discrepancy and must be weighed with the evidence of the actual call and intent.")
            if fid("P46") in available:
                paragraphs.append("Consider within its stated purpose the report of the words said outside and whether anything they convey supports the inference the State asks you to draw.")
        elif self.reference:
            choices = ["P10", "P11", "P17", "P23", "P24", "P25", "P26", "P66", "P46", "P48", "P31", "P49", "P32", "P33", "P28", "P45", "P52", "P35"]
            paragraphs = ["The State must prove in C01 that A01 incurred the separate readout duty and knowingly and fraudulently called the wrong marked ballot. Weigh the actual proof under reasonable doubt."]
            if {fid("P10"), fid("P11")} <= available:
                paragraphs.append("The whole totals are 673 and 674. The two reported candidates sum to 655 and 658. The signed margin for B01 goes from minus 1 to plus 76, a swing of 77. This arithmetic does not establish an individual wrong announcement.")
            if {fid("P23"), fid("P24"), fid("P25")} <= available:
                paragraphs.append("The inspector claims to have observed both marks and calls. His oral estimate is approximate, and he made no contemporaneous written record of the supposed miscalls.")
            if {fid(code) for code in ("P46", "P48", "P31", "P49")} <= available:
                paragraphs.append("Use the first sworn account within the admitted purpose. Its earlier timing for the reported break and words can test the live account. Its first-five-hundred estimate is separate from the account of about fifty overall.")
            if {fid("P45"), fid("P52")} <= available:
                paragraphs.append("The deputy's recollection supplies a key delivery time. The candidate denied changing the ballots. Separate timing, access and proof of a change.")
        else:
            self.filing(DEF, "closing", "The State has the burden. Apply reasonable doubt.")
            return
        laws = ["L061_OFFENSE", "L061_PROOF"]
        handling = ["P16", "P26", "P27"]
        if {fid(code) for code in handling} <= available:
            choices.extend(code for code in handling if code not in choices)
            laws.append("L061_COUNT")
            if role == PRO:
                paragraphs.append("Compare the clerk's ability to hear, the inspector's account of the facing clerks, and A01's description of laying the ballot down and moving it to the inspector. The State asks you to assess the opportunity to check the calls against the hands-and-full-view duty.")
            else:
                paragraphs.append("The tally clerk heard the calls across the table. The inspector doubted the busy clerks could see what happened on his side. A01 demonstrated placing a ballot on the table before moving it to the inspector. Compare the accounts with the hands-and-full-view duty. Assess the charged wrong reading and intent separately.")
        facts = [fid(c) for c in choices if fid(c) in available]
        docs = sorted({d for f in facts for d in self.c.access.facts[f]["doc_ids"]})
        self.filing(role, "closing", " ".join(paragraphs), fact_ids=facts, docs=docs, laws=laws)

    def serve_arguments(self):
        stage = self.c.stage["stage_id"]
        for identifier, row in self.c.s["arguments"].items():
            if row["stage"] == stage:
                for role in sorted(self.c.jurors):
                    packet = dict(argument_id=identifier, view=self.c.view(self.c.session(role)))
                    self.acknowledge(role, "argument_receipt", "acknowledge_argument", identifier, packet,
                                     obj(reason=S), dict(reason="Receive this argument or correction separately from evidence."))

    def directions(self):
        if self.reference:
            examples = {"J061_RETURN", "J061_PRIOR", "J061_CUSTODY"}
            for rule in self.c.eligible_instructions():
                if rule["id"] in examples:
                    self.call(DEF, "request_instruction", rule["id"], charge_id=COUNT, reason="Give this explicit permitted-use direction on the actual evidence.",
                              documents=sorted(self.c.instruction_sources(rule["id"])), law_ids=rule["legal_ids"])
        if self.owner.profile is None:
            self.candidate_turn()
        self.settle()
        for identifier, entry in self.c.s["instruction_requests"].items():
            if entry["decision"] is None:
                choices = self.c.instruction_options(identifier)
                self.judge("rule_instruction", identifier, choices, choices[0], "Apply the standard and identify any current limited use.")
        self.judge("issue_instructions", reason="Issue and record the directions supported by the current charge and permitted proof.")
        for role in sorted(self.c.jurors):
            self.acknowledge(role, "instruction_receipt", "acknowledge_instructions", None, self.c.instruction_packet(role),
                             obj(reason=S), dict(reason="I received the current trial directions."))

    def ballot(self):
        for role in sorted(self.c.jurors):
            packet = self.c.view(self.c.session(role))
            choices = packet["verdict_choices"][COUNT]
            self.owner.juror_views[role] = deepcopy(packet)
            schema = obj(reason=S, votes=obj(**{COUNT: obj(decision=enum(choices), reason=S)}))
            fixture = dict(reason="Cast one private ballot on the count.",
                           votes={COUNT: dict(decision="not_guilty", reason="Offline ballot fixture only.")})
            self.acknowledge(role, "jury_ballot", "vote_counts", None, packet, schema, fixture)
        self.judge("finalize_verdict", reason="Record the unanimous verdict or a split from the actual twelve separate ballots.")

    def stage_step(self):
        stage, kind = self.c.stage["stage_id"], self.c.stage["kind"]
        profile = self.owner.profile
        for role in (PRO, JUDGE) + ((DEF,) if self.reference else ()):
            self.read_available(role)
        if kind == "jury":
            self.ballot()
            return
        if kind == "instructions":
            self.directions()
        elif kind == "closing":
            if profile is None:
                self.candidate_turn()
            else:
                self.closing(DEF)
            self.closing(PRO)
            if profile is None:
                self.candidate_turn("objection_window")
            self.settle()
            self.serve_arguments()
        else:
            if stage == "preparation" and profile is not None:
                self.preparation()
            if stage == "r1_motion" and self.reference:
                self.motion("M061_FACE", "Identify the official-capacity branch and test the alleged duty without deciding the evidence.")
            if kind == "opening":
                self.opening()
            if kind == "examination":
                self.proof(stage)
            if stage == "r1_ruling" and self.reference:
                self.motion("M061_OFFICE", "Limit the oath to its foundation and keep the administration distinct from later filing.")
                self.motion("M061_RETURN", "Limit the later civil order and aggregate claims to their true purposes.", [did(5), did(6), did(9)])
            if stage in (STATE_CLOSE, FINAL_CLOSE):
                self.settle()
                self.judge("close_evidence", reason="Close the current actual proof with its settled objections and offers.")
            if stage == STATE_CLOSE and self.reference:
                self.motion(DIRECTED, "Test the closed State record for the official readout, alleged conduct and mental element.", [did(1), did(14)])
            if profile is None:
                self.candidate_turn()
            if stage == "r2_defense_proof" and self.c.s["defendant_elected"]:
                self.read_available(PRO)
                self.examine_topic(PRO, "R_ACCUSED", ("P41",), "illustrative_layout",
                                   "Where were the inspector and the two clerks when you showed the court how the table was arranged?")
                self.examine_topic(PRO, "R_ACCUSED", ("P27",), "readout_method",
                                   "Did you keep the ballot in your hands or lay it down before moving it to the inspector?")
            self.settle()
            if kind == "opening":
                self.serve_arguments()
        self.call(JUDGE, "advance")
