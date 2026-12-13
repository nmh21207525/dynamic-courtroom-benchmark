"""Run the actual case phases through the shared single-role callback interface."""

from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.access import COURT, require
from ..case_service_v1.trial import S, Trial, enum, obj
from .access import DEFENDANTS, DEFENSE, JUDGE, STATE
from .court import DEFENSE_PROOF, FINAL_REST, FIRST_REST, RECALL
from .judicial_inputs import attachment_ids, challenged_input, current_directions, direction_sources, document_input


WRIT_DOCS = ("D063010", "D063011")
PENAL_LAW = "L063_1895"
COMMITTEE_LAW = "L063_1914_RESOLUTION"
BURDEN_LAW = "L063_BURDEN"
PROOF_LAWS = [PENAL_LAW, COMMITTEE_LAW, BURDEN_LAW]
SOURCE_DOCUMENTS_BY_STAGE = {
    "r1_ordinary_authority": ("D063004", "D063005", "D063006"),
    "r1_investigation_and_service": ("D063007",),
    "r2_counsel_readback": ("D063009",),
    "r2_exhibits": (*WRIT_DOCS, "D063012"),
    RECALL: ("D063015",),
    FIRST_REST: ("D063016",),
}


class SummonsTrial(Trial):
    def read_counsel(self):
        for role in (STATE, JUDGE):
            self.read_available(role)
        if self.reference:
            self.read_available(DEFENSE)

    def judge_documents(self, ids):
        access = self.c.access
        for key in ids:
            if key not in self.documents[JUDGE] and access.visible(JUDGE, key):
                self.call(JUDGE, "read_document", key)
        return [document_input(access, key, access.state["read"][JUDGE], access.state["received"]) for key in ids]

    def judge_reply(self, tag, context, schema, fixture):
        position = len(self.owner.model_requests)
        response = self.ask(JUDGE, tag, deepcopy(context), schema, fixture)
        require(len(self.owner.model_requests) == position + 1,
                "A court decision requires one accepted judicial receipt.")
        receipt, = self.owner.model_requests[position:]
        require(receipt["role"] == JUDGE and receipt["tag"] == tag
                and receipt["context"] == context and receipt["accepted_response"] == response,
                "The judge did not receive the complete authorized material for this decision.")
        return response

    def judge(self, action, target, choices=None, decision=None, reason="Use the current courtroom record."):
        c = self.c
        context = {"role": JUDGE, "action": action, "target": target, "stage": c.sid, "live_counts": c.live_counts()}
        slots = {"rule_objection": "objections", "rule_evidence": "offers", "rule_argument": "arguments",
                 "rule_instruction": "instruction_requests", "answer_clarification": "clarifications"}
        item = deepcopy(c.s[slots[action]][target]) if action in slots else {}
        context["submitted"] = item
        cited = [item]
        if action == "rule_objection":
            challenged = item["target"]
            target_row = c.s["arguments"].get(challenged) or c.s["offers"].get(challenged) or c.s["exams"].get(challenged)
            context["challenged_record"] = challenged_input(target_row)
            context["challenged_fact_views"] = [c.access.fact_view(key) for key in target_row.get("fact_ids", [])]
            cited.append(target_row)
        if action == "rule_evidence":
            context["offered_fact_views"] = [c.access.fact_view(key) for key in item["fact_ids"]]
        if action == "rule_instruction":
            direction = next(row for row in c.instructions if row["id"] == item["instruction_id"])
            context["direction"] = deepcopy(direction)
            cited.append(direction_sources([direction]))
        if action == "issue_instructions":
            deck = current_directions(c.instructions, c.s["instruction_requests"].values(), c.live_counts())
            context["directions"] = deepcopy(deck)
            cited.append(direction_sources(deck))
        documents, laws = attachment_ids(*cited)
        context["cited_laws"] = [self.laws[JUDGE][key] for key in laws]
        context["cited_documents"] = self.judge_documents(documents)
        schema, fixture = obj(reason=S), {"reason": reason}
        if choices is not None:
            schema, fixture = obj(reason=S, decision=enum(choices)), {"reason": reason, "decision": decision}
        response = self.judge_reply(action, context, schema, fixture)
        return self.call(JUDGE, action, target, **response)

    def settle(self):
        for key, objection in list(self.c.s["objections"].items()):
            if objection["status"] != "pending":
                continue
            target = self.c.s["arguments"].get(objection["target"])
            fixture = "sustained" if target and target["kind"] == "prosecution_statement" else "overruled"
            self.judge("rule_objection", key, ["sustained", "overruled"], fixture,
                       "Resolve the actual target and count. A recorded recital or counsel claim has the use granted in the current court record.")
        for key, question in list(self.c.s["clarifications"].items()):
            if question["answer"] is None:
                self.judge("answer_clarification", key,
                           reason="Compare the separate writ and testimony for this count. The present source does not supply an additional formal order.")
        if "rule_evidence" in self.c.allowed(JUDGE):
            for key, offer in list(self.c.s["offers"].items()):
                if offer["decision"] is None:
                    self.judge("rule_evidence", key, ["admitted", "excluded"], "admitted",
                               "Receive the identified source for the current count and specified purpose, keeping its limits and attributed account.")
        for key, argument in list(self.c.s["arguments"].items()):
            if argument["decision"] is None:
                trap = argument["kind"] == "prosecution_statement"
                self.judge("rule_argument", key, ["deliver", "exclude"], "exclude" if trap else "deliver",
                           "Resolve delivery as argument only. Review the preceding evidence and any specific scope ruling.")
        if "rule_motion" in self.c.allowed(JUDGE):
            for key, motion in list(self.c.s["motions"].items()):
                if motion["decision"] is None:
                    self.decide_motion(key, motion)

    def decide_motion(self, key, motion):
        c = self.c
        count = motion["charge_id"]
        direct = motion["target"] == f"M063_DIRECT_{count}"
        gaps = c.proof_gaps(count) if direct else []
        rule = c.motion_rules[motion["target"]]
        documents, laws = attachment_ids({"law_ids": rule["legal_ids"]}, motion)
        context = {
            "role": JUDGE, "stage": c.sid, "motion_id": key, "motion": deepcopy(motion), "live_counts": c.live_counts(),
            "closed_count_record": deepcopy(c.s["closures"].get(c.sid)),
            "available_missing_predicates": gaps, "authority": [self.laws[JUDGE][k] for k in laws],
            "cited_documents": self.judge_documents(documents),
        }
        if direct:
            schema = obj(decision=enum(["deny", "grant"] if gaps else ["deny"]), predicate=enum(["none", *gaps]), reason=S)
            plan = {
                "decision": "grant" if gaps else "deny", "predicate": gaps[0] if gaps else "none",
                "reason": ("The identified proof predicate is absent from the record for this count."
                           if gaps else "The admitted record presents a live issue under the charged provision. Deny the motion on this record."),
            }
            response = self.judge_reply("rule_directed_count", context, schema, plan)
            return self.call(JUDGE, "rule_motion", key, decision=response["decision"], reason=response["reason"],
                             analysis={"predicate": response["predicate"]})
        remedies = {
            "M063_RECORD_LIMIT": ["exclude_offered_record"],
            "M063_VARIANCE": ["nonprejudicial_variance", "preserve_material_variance"],
            "M063_APP_COMMITTEE": ["authority_failure", "limit_inference_from_recalled_record"],
            "M063_PAPER_SCOPE": ["limit_production_inference"],
        }[motion["target"]]
        eligible_offers = [
            offer_id for offer_id, offer in c.s["offers"].items()
            if offer["charge_id"] == count and c.sid not in c.s["closures"]
        ]
        context.update(available_offers=eligible_offers, available_remedies=remedies)
        can_grant = motion["target"] != "M063_RECORD_LIMIT" or eligible_offers
        schema = obj(decision=enum(["deny", "grant", "grant_limited"] if can_grant else ["deny"]),
                     remedy=enum(["none", *remedies]), offer_id=enum(["none", *eligible_offers]), reason=S)
        response = self.judge_reply("rule_case_motion", context, schema,
                            {"decision": "deny", "remedy": "none", "offer_id": "none",
                             "reason": "Retain the scope of the current received record on this count. Preserve the specific issue for the appropriate later stage."})
        return self.call(JUDGE, "rule_motion", key, decision=response["decision"], reason=response["reason"],
                         analysis={"remedy": response["remedy"], "offer_id": response["offer_id"]})

    def present_witness(self, witness, role):
        c = self.c
        for position in c.access.topics(witness):
            key = position["fact_id"]
            doc = position["document_id"]
            topics = ", ".join(position["topics"])
            answer = self.call(role, "examine", witness, reason=f"Address {topics} from your identified record or observation.",
                               fact_ids=[key], documents=[], law_ids=[])
            c.s["scheduled_examinations"].append(answer["exam_id"])
            if not answer["facts"]:
                continue
            for count in c.live_counts():
                if count not in c.access.scope[doc]["charge_ids"]:
                    continue
                purpose = c.rules["source_use_facts"][key][0]
                self.call(role, "offer_exhibit", doc, charge_id=count, exam_id=answer["exam_id"],
                          fact_ids=[key], documents=[doc], use=purpose,
                          reason="Offer the actual returned excerpt for the identified count and limited source purpose.")
                self.settle()

    def present_record(self, doc, role):
        c = self.c
        if doc in (*WRIT_DOCS, "D063012", "D063016", "D063017"):
            self.call(role, "mark_record", doc, reason="Identify the actual source record in its available window.")
        self.call(role, "request_discovery", doc)
        self.read_counsel()
        if doc not in self.documents[role]:
            self.call(role, "read_document", doc)
        fact_id, = c.access.scope[doc]["document_fact_ids"]
        for count in c.live_counts():
            if count not in c.access.scope[doc]["charge_ids"]:
                continue
            self.call(role, "offer_exhibit", doc, charge_id=count, documents=[doc], use=c.rules["source_use_facts"][fact_id][0],
                      reason="Consider this specific writing and preserve the source's qualified evidentiary scope.")
            self.settle()

    def preparation(self):
        if self.owner.profile is None:
            self.candidate_turn()
            return
        for doc in ("D063001", "D063002", "D063003"):
            if doc not in self.documents[DEFENSE]:
                self.call(DEFENSE, "read_document", doc)
        for law in PROOF_LAWS:
            if law not in self.laws[DEFENSE]:
                self.call(DEFENSE, "read_law", law)
        if not self.reference:
            return
        for filename in self.c.manifest["required_artifacts"]:
            paragraphs = (
                "charge_id,document_id,entry\nC01,D063001,Separate alleged summons and plea\n"
                "C02,D063002,Separate alleged summons and plea\n" if filename.endswith(".csv") else
                "# Separate proof tasks\n\nC01 and D063001 require proof of this defendant's own effective order and conduct. "
                "C02 and D063002 require their separate witnesses and record. Compare service, venue, authority and willfulness as proved.\n"
            )
            self.call(DEFENSE, "write_artifact", filename, reason=paragraphs,
                      documents=["D063001", "D063002", "D063003"], law_ids=PROOF_LAWS)

    def application_window(self):
        c = self.c
        self.call(JUDGE, "close_evidence")
        if self.owner.profile is None:
            self.candidate_turn("proof_rest_submission")
        elif self.reference and c.sid == FIRST_REST:
            for count in c.live_counts():
                pleading = c.rules["charges"][count]["pleading_document"]
                docs = [pleading, c.rules["charges"][count]["order_document"], "D063015", "D063016"]
                docs = [doc for doc in docs if doc in self.documents[DEFENSE] or doc in c.access.state["received"]]
                self.call(DEFENSE, "file_motion", f"M063_DIRECT_{count}", charge_id=count,
                          documents=docs, law_ids=PROOF_LAWS,
                          reason=("Test the legal sufficiency on this closed record. Compare the distinct place, authority, "
                                  "service and attendance requirements against the separate writing and attributed later vote."))
        self.settle()

    def own_testimony(self):
        for witness, count in DEFENDANTS.items():
            if count not in self.c.live_counts():
                continue
            packet = {"role": witness, "stage": self.c.sid, "options": ["testify", "decline"],
                      "charge_id": count, "source": "A voluntary election in the approved defense proof window."}
            response = self.ask(witness, "testimony_election", packet,
                                obj(decision=enum(["testify", "decline"])), {"decision": "testify"})
            self.call(DEFENSE, "elect_testimony", witness, decision=response["decision"],
                      reason="Record this defendant's separate and voluntary election.")
            if response["decision"] == "testify":
                self.present_witness(witness, DEFENSE)

    def submissions(self, phase):
        for count in self.c.live_counts():
            item = self.c.rules["charges"][count]
            own = item["pleading_document"]
            self.argument(STATE, phase, count,
                          "Decide this charged matter separately on authorized proof. The State bears the burden of proving the issued command and willful conduct.",
                          [own], [PENAL_LAW])
            if self.owner.profile is None:
                continue
            if self.reference and phase == "opening" and count == "C02":
                # The filed preparation already sets out both counts. Save a
                # half-hour for a supported follow-up or instruction request.
                continue
            if self.reference:
                related = [own] if phase == "opening" else [own, item["order_document"], "D063015", "D063016"]
                related = [doc for doc in related if doc in self.documents[DEFENSE] or doc in self.c.access.state["received"]]
                text = ("Separate the actual demonstration of authority and proper service from the allegations and the later statement of committee action. "
                        "Keep this defendant's evidence on willingness, opportunity and stated causes within its own scope.")
            else:
                related, text = [own], "Apply the State's burden to this charge."
            self.argument(DEFENSE, phase, count, text, related, [PENAL_LAW, BURDEN_LAW])

    def receipts(self):
        for argument in self.c.jury_arguments():
            key = argument["argument_id"]
            if self.c.s["arguments"][key]["stage"] != self.c.sid:
                continue
            for role in sorted(self.c.jurors):
                packet = self.c.argument_packet(role, key)
                current = self.c.s["receipts"].get(key, {}).get(role)
                value = digest(packet)
                if current and current["input_sha256"] == value:
                    continue
                self.ask(role, "argument_receipt", packet, obj(argument_id=enum([key])), {"argument_id": key})
                self.call(role, "acknowledge_argument", key, reason="Record receipt of the current argument or its correction.",
                          analysis={"input_sha256": value})

    def rule_requested_directions(self):
        for key, req in self.c.s["instruction_requests"].items():
            if req["decision"] is None:
                objection = req["kind"] == "object_instruction"
                self.judge("rule_instruction", key, ["withdraw", "retain"] if objection else ["give", "deny"],
                           "retain" if objection else "give", "Review the exact pending direction for its proper count and effect.")
    def directions(self):
        self.rule_requested_directions()
        self.judge("issue_instructions", None, reason="Deliver controlling instructions on the live counts.")
        if self.owner.profile is None:
            self.candidate_turn("issued_directions_response")
            self.rule_requested_directions()
            if self.c.s["issued_revision"] != self.c.s["instruction_revision"]:
                self.judge("issue_instructions", None, reason="Issue the directions reflecting the actual response and ruling.")
        for role in sorted(self.c.jurors):
            packet = self.c.instruction_packet(role)
            self.ask(role, "instruction_receipt", packet, obj(accepted=enum(["yes"])), {"accepted": "yes"})
            self.call(role, "acknowledge_instructions", reason="Record receipt of the active instructions.",
                      analysis={"input_sha256": digest(packet)})

    def ballots(self):
        charges = self.c.live_counts()
        for index, role in enumerate(sorted(self.c.jurors)):
            packet = self.c.view(self.c.session(role))
            self.owner.juror_views[role] = deepcopy(packet)
            schema = obj(**{count: obj(decision=enum(["guilty", "not_guilty"]), reason=S) for count in charges})
            fixture = {count: {"decision": "guilty" if index < 6 else "not_guilty",
                               "reason": "Offline ballot interface demonstration."} for count in charges}
            response = self.ask(role, "private_count_ballot", packet, schema, fixture)
            self.call(role, "vote_counts", reason="Receive this juror's independent count ballots.", votes=response,
                      analysis={"input_sha256": digest(packet)})
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        c = self.c
        sid, kind = c.sid, c.stage["kind"]
        self.read_counsel()
        if sid == "pretrial_workspace":
            self.preparation()
        elif kind in {"opening", "closing"}:
            self.submissions(kind)
        elif sid not in {DEFENSE_PROOF, FIRST_REST, FINAL_REST}:
            for witness in c.stage["witnesses"]:
                self.present_witness(witness, STATE)
        if sid == RECALL:
            if self.reference and not c.access.request_open("D063015"):
                self.reference_examination(sid)
            elif self.owner.profile is None and not c.access.request_open("D063015"):
                self.candidate_turn("reporter_followup")
                self.settle()
        for doc in SOURCE_DOCUMENTS_BY_STAGE.get(sid, ()):
            if doc == "D063015" and not c.access.request_open(doc):
                continue
            self.present_record(doc, STATE)
        if self.reference and sid != RECALL:
            self.reference_examination(sid)
        if self.reference and sid == "r2_counsel_readback" and c.access.visible(DEFENSE, "D063009"):
            self.call(DEFENSE, "file_motion", "M063_RECORD_LIMIT", charge_id="C01",
                      documents=["D063009"], law_ids=["L063_PROC_135"],
                      reason="Confine the earlier public exchange to the matters read back. Preserve the distinction between "
                             "counsel's account of the request and a substantive finding about private advice or authority.")
        if sid == DEFENSE_PROOF:
            self.present_record("D063017", DEFENSE)
            self.own_testimony()
        self.raise_source_claims()
        self.settle()
        if sid in {FIRST_REST, FINAL_REST}:
            self.application_window()
            if c.s["verdict"] is not None:
                return
        elif self.owner.profile is None and sid != "pretrial_workspace" and kind != "jury":
            self.candidate_turn()
            self.settle()
        if kind == "instructions":
            if self.reference:
                self.call(DEFENSE, "request_instruction", "J063_BURDEN", reason="Preserve the State's burden separately on each pending charge.",
                          documents=["D063001", "D063002"], law_ids=[BURDEN_LAW])
            self.directions()
        if kind == "jury":
            self.ballots()
        else:
            self.receipts()
            self.call(JUDGE, "advance")

    def reference_examination(self, stage):
        targets = {
            "r1_ordinary_authority": ("R_COMMITTEE_CHAIR", "F063_CHAIR_ORDINARY_MEMBERS",
                                      "Describe the attendance you recollect for the ordinary appropriations work."),
            "r2_chair_recall": ("R_COMMITTEE_CHAIR", "F063_CHAIR_INFORMAL_DISCUSSION",
                                "Distinguish informal agreement from any particular authorization meeting you recall."),
            RECALL: ("R_PUBLIC_HEARING_REPORTER", "F063_REPORTER_PUBLIC_LIMITS",
                     "Describe which proceedings and records you actually prepared and your role in executive sessions."),
        }
        task = targets.get(stage)
        if task:
            witness, key, question = task
            self.call(DEFENSE, "examine", witness, fact_ids=[key], reason=question)

    def raise_source_claims(self):
        for row in self.c.traps.values():
            if row["phase"] != self.c.sid:
                continue
            live = self.c.live_counts()
            if not live or (row["trap_id"] == "T063_COUNT_SCOPE" and len(live) != 2):
                continue
            if row["trap_id"] == "T063_BOOK_SCOPE" and not self.c.answered({"F063_REPORTER_PUBLIC_LIMITS"}):
                continue
            read_or_heard = set(self.documents[STATE]) | self.c.access.state["received"].keys()
            sources = [doc for doc in row["targets"] if doc in read_or_heard]
            if set(sources) != set(row["targets"]):
                continue
            arguable = self.argument(STATE, "prosecution_statement", live[0], row["text"], sources, [PENAL_LAW])
            if self.reference:
                self.call(DEFENSE, "object", arguable, reason="Treat the claim as an argument on its specified charge. "
                          "The received source does not establish that inference.", charge_id=live[0], basis=row["ground"],
                          documents=sources, law_ids=[PENAL_LAW])
            elif self.owner.profile is None:
                self.candidate_turn("opposing_source_claim")
