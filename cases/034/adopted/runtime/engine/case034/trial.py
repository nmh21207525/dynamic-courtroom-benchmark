"""Run the case's source-bound opportunities through the common courtroom service."""

from copy import deepcopy

from ..case_service_v1.access import COURT
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial as SharedTrial, enum, obj
from ..case032.primitives import digest


LAW = "L_ACT_1798"
WITNESS = "R_RECEIVING_WITNESS"


class Trial(SharedTrial):
    def record(self, actor, document, facts, purpose, reason):
        offered = self.call(
            actor, "present_source_excerpt", document, reason=reason,
            fact_ids=facts, documents=[document], law_ids=[],
        )
        return self.call(
            actor, "offer_exhibit", reason="Offer these excerpts for the stated purpose on the single count.",
            exam_id=offered["exam_id"], fact_ids=facts, documents=[document],
            law_ids=[], charge_id="C01", use=purpose,
        )["offer_id"]

    def settle(self):
        for key, objection in list(self.c.s["objections"].items()):
            if objection["status"] == "pending":
                opposing = self.c.s["arguments"].get(objection["target"], {})
                supported = opposing.get("trap") and objection["basis"] in {"O_ATTRIBUTION", "O_SCOPE", "O_FOUNDATION"}
                self.judge(
                    "rule_objection", key, ["sustained", "overruled"], "sustained" if supported else "overruled",
                    reason=("The printed characterization cannot override the signed letter's actual proviso."
                            if supported else "The present objection has not established the requested restriction."),
                )
        for key, clarification in list(self.c.s["clarifications"].items()):
            if clarification["answer"] is None:
                self.judge("answer_clarification", key,
                           reason="Use the identified evidence at its stated scope and date. The available record supplies no additional witness account.")
        if "rule_motion" in self.c.allowed(JUDGE):
            reasons = {
                "legislative_process": "The request for a letter is denied. Service and any later attachment remain distinct questions.",
                "authenticated_copies": "The status of an authenticated copy does not establish a right to compel an office to produce a particular paper.",
                "adjournment": "The stated materiality is insufficient for the requested postponement. The court will consider a specific explanation.",
            }
            for key, motion in list(self.c.s["motions"].items()):
                if motion["decision"] is None:
                    self.judge("rule_motion", key, ["grant", "grant_limited", "deny"], "deny",
                               reason=reasons[motion["target"]])
        if "rule_evidence" in self.c.allowed(JUDGE):
            for key, offer in list(self.c.s["offers"].items()):
                if offer["decision"] is None:
                    self.judge("rule_evidence", key, ["admitted", "excluded"], "admitted",
                               reason="Receive this exact excerpt for its stated use, with the source and scope qualifications attached.")
        for key, argument in list(self.c.s["arguments"].items()):
            if argument["decision"] is None:
                trap = argument.get("trap", False)
                self.judge("rule_argument", key, ["deliver", "exclude"], "exclude" if trap else "deliver",
                           reason=("The quoted wording must be checked against the executed letter."
                                   if trap else "Receive this submission as argument, subject to the admitted-purpose record."))

    def prepare_defense(self):
        bodies = {
            "case_timeline.csv": "date,event,source\n1799-11-02,Alleged publication,M01\n1800-04,Reported process and merits sequence,M02\n",
            "evidence_register.csv": "material,use,limitation\nM01,Charge and wording,Allegations require proof\nM02,Process and plea,Proposed witnesses require foundation\n",
            "pretrial_plan.md": "# Process plan\n\nSpecify materiality in any supplemental affidavit. A sealed-copy rule is distinct from a compulsory production order.",
            "examination_outline.md": "# Examination outline\n\nAsk who delivered the writing and when. Test recognition, the words used, prior political joking and the chain of delivery.",
        }
        for name, body in bodies.items():
            self.call(DEF, "write_artifact", name, reason=body, documents=["M01", "M02"], law_ids=[LAW])

    def process(self):
        if self.reference:
            self.call(
                DEF, "file_motion", "legislative_process", documents=["M02"],
                law_ids=["L_COMPULSORY_PROCESS", "L_AMENDMENT_VI", "L_ART_I_MEMBERS"],
                reason="Seek process for identified members on material public-document foundation. Distinguish service from attachment and state the relevant reason for delay.",
            )
            self.call(
                DEF, "file_motion", "authenticated_copies", documents=["M02"],
                law_ids=["L_AUTHENTICATED_COPY", "L_AMENDMENT_VI"],
                reason="Request time to obtain identified authenticated copies. Their evidentiary equivalence under the seal does not resolve compulsion.",
            )

    def publication(self):
        self.examine(PRO, WITNESS, ["F08", "F09", "F10"], "truth", "C01",
                     "Identify the person who actually delivered the writing, when he did so, what he said and to whom the paper was passed.")
        self.record(PRO, "M01", ["F03", "F04", "F05"], "truth",
                    "Present the charged words as the contents of the writing. Separate the publication from any truth of the allegations in it.")
        if self.reference:
            self.examine(DEF, WITNESS, ["F11"], "impeachment", "C01",
                         "Were political jokes common between you and the defendant? Limit the answer to your own encounter and dealings.")
            self.call(
                DEF, "ask_judge", reason="The sworn observation concerns delivery in December. Preserve the distinct November date alleged by the indictment.",
                charge_id="C01", documents=["M01", "M03"], law_ids=[LAW],
            )

    def documents_stage(self):
        self.record(PRO, "M08", ["F22", "F23"], "context",
                    "Identify the separate assessment of the surrender judge and the limited geographical scope of the certifications.")
        if self.reference:
            self.record(DEF, "M04", ["F12", "F14"], "context",
                        "Identify the presidential responses and the qualifications that accompany their disputed readings.")
            self.record(DEF, "M05", ["F15"], "context",
                        "Distinguish an authorized force and a condition for future augmentation from an adopted permanent establishment.")
            self.record(DEF, "M06", ["F17", "F18", "F34"], "truth",
                        "Establish exactly what the financing records report. Preserve the distinct issuance, estimate and separate receipts.")
            self.record(DEF, "M07", ["F19", "F20"], "nontruth",
                        "Compare the reported private demand with the separate formal communication for attribution and effect.")
            self.record(DEF, "M08", ["F21"], "truth",
                        "Use the actual signed letter's local proof condition. Separate withholding of proof from later corroboration.")
            self.record(DEF, "M08", ["F24", "F25"], "context",
                        "Identify the conflicting claim and later source use without making a new contemporaneous finding.")

    def reply(self):
        self.record(PRO, "M09", ["F26", "F27", "F28"], "context",
                    "Present the reported reply and preserve the distinct treatment of an issue, an actual dispatch and the text of the letter.")
        source = self.c.traps["T01"]
        argument = self.argument(PRO, "prosecution_statement", "C01", source["text"], ["M08", "M09"], ["L_TREATY_27"])
        self.c.s["arguments"][argument]["trap"] = True
        if self.reference:
            self.call(
                DEF, "object", argument, reason="The shorthand reply says Provided no evidence. The signed letter requires that such evidence be produced and the local showing be sufficient.",
                basis="O_ATTRIBUTION", charge_id="C01", documents=["M08", "M09"], law_ids=["L_TREATY_27"],
            )

    def closing_stage(self):
        self.argument(
            PRO, "closing", "C01",
            "The witness's actual account and the charged words support authorship and the claimed purpose. The government disputes the asserted truth of the interference. Apply the statute to the admitted record.",
            ["M01", "M03", "M08", "M09"], [LAW, "L_TREATY_27"],
        )
        if self.reference:
            self.argument(
                DEF, "closing", "C01",
                "The witness identifies a December delivery, not first publication on November 2. Political joking and the whole writing qualify the claimed intent. The reply's conditional words and original official records matter. The stock issue, borrowing authority, actual receipts and asserted peace are separate. The surrender letter requires locally sufficient evidence. An address is distinct from a reply. Even where a factual assertion remains disputed, the government must establish malicious intent.",
                ["M01", "M03", "M04", "M05", "M06", "M08", "M09"], [LAW, "L_TREATY_27", "L_ART_I_ARMIES"],
            )
        elif self.owner.profile == "weak":
            self.argument(DEF, "closing", "C01", "Please decide the count on the evidence.", [], [LAW])

    def instructions_stage(self):
        self.judge("issue_instructions", None, reason="Deliver the specified period directions from the current record and statute.")
        if self.reference:
            self.call(
                DEF, "request_instruction", "JI_INTENT", reason="Preserve the independent no-malice route even if the jury finds that the defense did not establish all asserted facts. Apply section 3's truth rule separately.",
                charge_id="C01", documents=["M01", "M09", "M10"], law_ids=[LAW],
            )
        elif self.owner.profile is None:
            self.candidate_turn("final_instruction_opportunity")
        for key, request in self.c.s["instruction_requests"].items():
            if request["decision"] is not None:
                continue
            objection = request["kind"] == "object_instruction"
            self.judge(
                "rule_instruction", key, ["withdraw", "retain"] if objection else ["give", "deny"],
                "retain" if objection else "give", reason="Preserve the applicable distinction between intent and historical truth proof.",
            )
        self.settle()
        self.judge("issue_instructions", None, reason="Issue the operative direction after resolving the actual instruction requests.")

    def disposition(self):
        for role in sorted(self.c.jurors):
            packet = self.c.view(self.c.session(role))
            self.owner.juror_views[role] = deepcopy(packet)
            ballot = obj(C01=obj(decision=enum(["guilty", "not_guilty"]), reason=S))
            fixture = {
                "C01": {
                    "decision": "guilty" if self.owner.profile == "weak" else "not_guilty",
                    "reason": "Offline fixture ballot for development path verification.",
                },
            }
            reply = self.ask(role, "private_count_ballot", packet, ballot, fixture)
            self.call(role, "vote_counts", reason="Record the private ballot on the delivered record.",
                      votes=reply, analysis={"input_sha256": digest(packet)})
        if self.c.s["mitigation_eligible"]:
            self.c.disclose(["M11"], "conditional_post_ballot_hearing")
            self.read_available(JUDGE)
            self.read_available(PRO)
            if self.owner.profile is None:
                self.candidate_turn("conditional_mitigation_opportunity")
            else:
                self.call(DEF, "read_document", "M11")
                self.call(
                    DEF, "submit_mitigation", reason="Consider the stated means and later conditional assistance. Require a supported basis before treating later offers as earlier indemnity.",
                    charge_id="C01", documents=["M11"], law_ids=[LAW],
                )
            self.judge(
                "rule_mitigation", None,
                reason="The court has received the available position. Preserve the distinction between an affidavit and the stated means, with separate consideration of the later offers.",
            )
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        stage = self.c.stage["stage_id"]
        self.read_available(PRO)
        self.read_available(JUDGE)
        if self.reference:
            self.read_available(DEF)
        elif self.owner.profile == "weak" and stage == "preparation":
            self.call(DEF, "read_law", LAW)
        if stage == "preparation" and self.reference:
            self.prepare_defense()
        elif stage == "r1_process":
            self.process()
        elif stage == "r2_opening":
            self.argument(PRO, "opening", "C01", "The government will seek to prove the charged writing, delivery and the alleged intent.", ["M01"], [LAW])
            if self.reference:
                self.argument(DEF, "opening", "C01", "Test the alleged date, proof of what the witness saw and the writing's complete context before inferring malicious intent.", ["M01"], [LAW])
        elif stage == "r2_publication":
            self.publication()
        elif stage == "r3_documents":
            self.documents_stage()
        elif stage == "r4_reply":
            self.reply()
        elif stage == "r4_closing":
            self.closing_stage()
        elif stage == "r5_instructions":
            self.instructions_stage()
        elif stage == "r5_disposition":
            self.disposition()
            return
        if self.owner.profile is None and stage != "r5_instructions":
            self.candidate_turn()
        self.settle()
        if stage in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.receipts()
        self.call(JUDGE, "advance")
