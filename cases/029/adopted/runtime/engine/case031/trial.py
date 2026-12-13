"""Drive the registered four-round court with bounded participant callbacks."""
from __future__ import annotations

import copy
import json

from ..case032.primitives import digest, english
from ..case_service_v1.access import AccessRejected, require
from ..agent_control import OpportunityGuard,already_failed,mark_failure
from ..case_service_v1.trial import S, Trial, enum, obj, validate
from .court import (
    APPEARANCE, APPOINTMENT, BOOKING, CLOSING, COMPLAINT, CO_COUNSEL, DEFENDANT_A,
    DEFENDANT_B, DEFENSE, FACIAL_RULING, FACIAL_SUBMISSION, FINAL_CLOSE, ID_RELIEF,
    INSTRUCTIONS, JUDGE, LATE_RELIEF, REBUTTAL, STATE, STATE_PRESENTATION, STATE_REST,
)

TAKING_DOCUMENTS = {12, 14, 21, 24, 26, 31, 33, 34, 35, 36, 37, 39, 41, 44, 45, 46, 51, 54, 63, 66, 72, 73, 74, 77, 80, 82, 85}
RECEIVING_DOCUMENTS = {12, 21, 29, 34, 35, 36, 37, 44, 45, 46, 54, 56, 59, 63, 66, 69, 74, 77, 82}
PRETENSE_DOCUMENTS = {13, 14, 15, 17, 18, 19, 20, 22, 23, 25, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37,
                      39, 40, 41, 42, 43, 44, 45, 47, 48, 49, 52, 53, 56, 57, 58, 59, 64, 65, 66, 67, 69,
                      71, 75, 76, 77, 79, 80, 82, 84, 95, 104, 105, 106}
ROLE_MOTION_TEXT = {
    "facial_pleading": "The certified wording attributes obtaining to the asserted federal capacity. "
                       "Apply the distinct State elements and preserve the affected count and party.",
    "date_variance": "Compare the original certified date, the recalled date and the actual requested wording. "
                     "Preserve the opportunity to contest prejudice on the specific count.",
    "municipal_variance": "Address the actual proposed place wording while retaining the certified text. "
                          "Any amendment concerns the identified count and the stated lack or presence of prejudice.",
    "identification_mistrial": "Compare the separate choices made after borrowing glasses and the change in confidence. "
                               "A specific direction is available and must reach the recipients if ordered.",
    "refresh_booking_b": "Assess this officer's own identification and present need. "
                         "Keep any allowed answer within that dated examination.",
    "refresh_booking_c": "Consider this separate memorandum and the witness's stated need for it.",
    "restore_occupation_answer": "Retain the earlier record, account for the actual intervening strike "
                                 "and limit any reinstatement to the specific answer.",
    "reported_authority_limit": "The witness attributed a name to the paper. Limit the inference to the reported "
                                "words and conduct, preserving the adverse evidence about reliance.",
    "limit_complaint_use": "Assess the actual foundation, exact wording and live denial. "
                           "Preserve the limited use and the signing explanation.",
}
DEFAULT_MOTION_ORDERS = {
    "date_variance": "grant_limited", "municipal_variance": "grant_limited",
    "refresh_booking_b": "grant", "refresh_booking_c": "grant",
    "restore_occupation_answer": "grant_limited", "identification_mistrial": "grant_limited",
    "limit_complaint_use": "grant_limited", "limit_bank_copy": "grant_limited",
    "reported_authority_limit": "grant_limited",
}

# The reference profile uses different proof for each issue. The weak profile
# encounters the same case and may leave some of these opportunities unused.
REFERENCE_QUESTIONS = {
    "r2_witness_inventory": ((12, "What did you actually see, and on what price basis did you estimate value?"),),
    "r2_first_direct_continued": ((17, "Separate the described objects from any statement about their character."),
                                  (18, "What precisely was proposed, and what did you actually do?")),
    "r3_name_and_property_cross": ((24, "What did you say about acquiring and selling the stock?"),
                                  (26, "Distinguish the estimate from its underlying measurement and price basis.")),
    "r3_payment_and_report_cross": ((29, "Who did you actually pay, where, and what followed?"),
                                   (30, "What could you actually identify about the paper and its asserted authority?")),
    "r4_authority_examination": ((42, "Limit the response to the witness's own office, authority and practice."),
                                 (43, "Distinguish personal receipt of a record from another office's activity.")),
    "r4_custody_practice": ((46, "Distinguish the record holder's observed custody from claims about who placed the goods."),),
    "r4_bank_foundation": ((47, "Distinguish the instrument from payment and identify the personal limits of this account."),
                           (48, "Which figures come from the copy, who prepared it, and what was personally handled?"),
                           (49, "Identify the cash paid, the instruments and the actual recipient you observed.")),
    BOOKING: ((55, "Distinguish the reported uncertainty from your own recollection."),
              (56, "Identify the specific documents and separate the dates and purposes.")),
    REBUTTAL: ((81, "Identify the sworn statement, the markings and the actual signing foundation."),
               (82, "State the live account, including how the threat allegation is denied.")),
    COMPLAINT: ((84, "Identify the differences among signing, making the document and knowing the statements in it."),),
}

class IndictmentTrial(Trial):
    def __init__(self, owner):
        super().__init__(owner)
        self.documents[CO_COUNSEL] = {}
        self.laws[CO_COUNSEL] = {}

    def ask(self, role, tag, context, schema, fixture):
        if role == DEFENSE and self.owner.profile is not None and not self.owner.mock and self.owner.defense is None:
            english(context)
            result = copy.deepcopy(fixture)
            english(result)
            validate(result, schema)
            self.owner.model_requests.append({
                "role": role, "tag": tag, "context": copy.deepcopy(context), "schema": copy.deepcopy(schema),
                "accepted_response": copy.deepcopy(result), "fixture": True,
            })
            return result
        return super().ask(role, tag, context, schema, fixture)

    def read_for(self, role, documents=(), laws=()):
        for doc in documents:
            if doc not in self.documents[role]:
                self.call(role, "read_document", doc)
        for law in laws:
            if law not in self.laws[role]:
                self.call(role, "read_law", law)

    def known_motion_sources(self, role, subject):
        rule = self.c.motion_rules[subject]
        self.read_for(role, rule["requires_read"], rule["legal_ids"])
        return {"documents": list(rule["requires_read"]), "law_ids": list(rule["legal_ids"])}

    def counsel_window(self, role, tag):
        if already_failed(self.c):
            return None
        guard = OpportunityGuard()
        while True:
            packet = {
                "view": self.c.view(self.c.session(role)), "read_sources": self.sources(role),
                "last_results": [r for r in self.history if r["role"] == role][-6:],
                "notice": "Use an allowed action with its public parameters in parameters_json. "
                          "Choose yield_turn after using this opportunity. Act only for the identified role.",
            }
            reply = self.ask(role, tag, packet, obj(action=S, parameters_json=S), None)
            try:
                validate(reply, obj(action=S, parameters_json=S))
                english(reply)
                if reply["action"] == "yield_turn":
                    return packet, reply
                fields = json.loads(reply["parameters_json"])
                require(isinstance(fields, dict) and "action" not in fields, "Use the action's public fields.")
                result = self.call(role, reply["action"], **fields)
            except (AccessRejected, ValueError, TypeError) as error:
                result = {"error": str(error)}
                self.rejections.append({"role": role, "stage": self.c.sid, **result})
                self.c.emit("candidate_rejected", role, {"action": reply.get("action") if isinstance(reply,dict) else None, **result}, {role})
            self.history.append({"role": role, "request": reply, "result": result})
            failed, signature = guard.observe(reply, result)
            if failed:
                mark_failure(self.c, role, signature, guard=guard)
                return packet, reply

    def candidate_window(self, tag="candidate_turn"):
        if self.owner.profile is None:
            return self.counsel_window(DEFENSE, tag)
        return None

    def judge_order(self, action, target=None, choices=(), default=None, reason="", *,
                    evidence=None, documents=(), laws=(), **bound):
        self.read_for(JUDGE, documents, laws)
        packet = {
            "role": JUDGE, "stage": self.c.sid, "action": action, "target": target,
            "live_charge_ids": self.c.live_counts(), "record": copy.deepcopy(evidence),
            "read_sources": {
                "documents": [self.documents[JUDGE][d] for d in documents],
                "law": [self.laws[JUDGE][law] for law in laws],
            },
        }
        schema = obj(reason=S, decision=enum(choices)) if choices else obj(reason=S)
        fixture = {"reason": reason}
        if choices:
            fixture["decision"] = default
        reply = self.ask(JUDGE, action, packet, schema, fixture)
        return self.call(JUDGE, action, target, documents=list(documents), law_ids=list(laws), **bound, **reply)

    def file(self, role, subject, count, reason=None, *, assent=False):
        sources = self.known_motion_sources(role, subject)
        return self.call(role, "file_motion", subject, charge_id=count,
                         reason=reason or ROLE_MOTION_TEXT.get(subject, self.c.motion_rules[subject]["title"]),
                         analysis={"assent": assent}, **sources)

    def response(self, key, row, role=None):
        c = self.c
        role = role or c.opposing_role(row)
        if role == row["actor"] or role in row["responses"] or role in row["response_windows"]:
            return
        if role == DEFENSE and self.owner.profile is None:
            packet, reply = self.counsel_window(role, "motion_response_window")
            if role not in c.s["motions"][key]["responses"]:
                c.record_unused_response(role, key, packet, reply)
            return
        sources = self.known_motion_sources(role, row["target"])
        packet = {"role": role, "stage": c.sid, "motion_id": key, "motion": copy.deepcopy(row),
                  "read_sources": {name: [self.documents[role][d] for d in sources["documents"]]
                                   if name == "documents" else [self.laws[role][law] for law in sources["law_ids"]]
                                   for name in ("documents", "law")}}
        fixture = ROLE_MOTION_TEXT.get(row["target"], "Apply the particular source scope and permit the relevant party to be heard.")
        if self.owner.profile == "weak" and role == DEFENSE:
            fixture = "The defense submits the application for decision."
        if row["target"] in {"headquarters_stipulation", "shared_client_scope"}:
            packet["assent_scope"] = sorted(c.agreement_roles(row))
            fixture_choice = "assent" if role in c.agreement_roles(row) and self.reference else "no_assent"
            response = self.ask(role, "motion_response", packet, obj(reason=S, position=enum(["assent","no_assent"])),
                                {"reason": fixture, "position": fixture_choice})
            assent = response["position"] == "assent"
        else:
            response = self.ask(role, "motion_response", packet, obj(reason=S), {"reason": fixture})
            assent = False
        self.call(role, "respond_motion", key, reason=response["reason"], analysis={"assent": assent}, **sources)

    def decide_motion(self, key):
        self.response(key, self.c.s["motions"][key])
        row = self.c.s["motions"][key]
        subject = row["target"]
        rule = self.c.motion_rules[subject]
        args = {}
        if subject in {"identification_mistrial", "late_argument_relief"}:
            args["alternatives"] = ["limiting_instruction", "exclude_challenged_use"]
        if subject == "restore_occupation_answer":
            args["fact_ids"] = list(self.c.rules["named_source_effects"]["general_occupation_answer"])
        if subject == "limit_complaint_use":
            args["fact_ids"] = [self.c.rules["complaint_quote_fact_id"]]
        if subject == "limit_bank_copy":
            args["fact_ids"] = [f for f in ("F031048-02",) if f in self.c.returned()]
        if subject == "reported_authority_limit":
            args["fact_ids"] = [f for f in ("F031017-01", "F031017-03") if f in self.c.returned()]
        options = rule["decisions"]
        default = DEFAULT_MOTION_ORDERS.get(subject, "deny")
        if subject in {"headquarters_stipulation", "shared_client_scope"}:
            for role in sorted(self.c.agreement_roles(row)):
                self.response(key, self.c.s["motions"][key], role)
            row = self.c.s["motions"][key]
            if self.c.agreement_roles(row) <= self.c.declared_assents(row):
                default = "grant_limited"
            else:
                options = ["deny"]
        if "fact_ids" in args and not args["fact_ids"]:
            options, default = ["deny"], "deny"
        return self.judge_order(
            "rule_motion", key, options, default,
            ROLE_MOTION_TEXT.get(subject, "Resolve the actual request within the operative source and count."),
            evidence=row, documents=rule["requires_read"], laws=rule["legal_ids"], **args,
        )

    def settle(self, *, motions=True):
        c = self.c
        for key, entry in list(c.s["objections"].items()):
            if entry["status"] == "pending":
                target = entry["target"]
                actual = c.s["exams"].get(target)
                if actual:
                    actual = {key: value for key, value in actual.items() if key != "callback_input"}
                    actual["returned_facts"] = [c.access.fact_view(fact) for fact in actual["fact_ids"]]
                else:
                    actual = c.s["offers"].get(target) or c.s["arguments"].get(target)
                self.judge_order("rule_objection", key, ["sustained", "overruled"], "sustained",
                                 "Limit the effect of the identified unsupported premise, proffer or testimony.",
                                 evidence={"objection": entry, "actual_target": actual})
        for key, entry in list(c.s["clarifications"].items()):
            if entry["answer"] is None:
                self.judge_order("answer_clarification", key, reason="Use the recorded source and its separate limits.",
                                 evidence=entry, documents=entry["documents"], laws=entry["law_ids"])
        if motions and "rule_motion" in c.allowed(JUDGE):
            for key in list(c.s["motions"]):
                if c.s["motions"][key]["decision"] is None:
                    self.decide_motion(key)
                    if c.s["termination_pending"]:
                        return
        for key, offer in list(c.s["offers"].items()):
            if offer["decision"] is None:
                blocked = set(c.s["struck_facts"])
                for motion in c.s["motions"].values():
                    if motion["target"] != "limit_complaint_use":
                        blocked.update(motion["blocked_facts"])
                excluded = bool(blocked.intersection(offer["fact_ids"]))
                self.judge_order("rule_evidence", key, ["excluded"] if excluded else ["admitted", "excluded"],
                                 "excluded" if excluded else "admitted",
                                 "Decide the actual offered material in its stated purpose and count.",
                                 evidence={"offer": offer, "answers": [c.access.fact_view(f) for f in offer["fact_ids"]]},
                                 documents=offer["documents"])
        for key, row in list(c.s["arguments"].items()):
            if row["decision"] is None:
                default = "exclude" if row["kind"] == "prosecution_statement" and c.sid != CLOSING else "deliver"
                self.judge_order("rule_argument", key, ["deliver", "exclude"], default,
                                 "Apply the current argument scope. Argument supplies no evidence.",
                                 evidence=row, documents=row["documents"], laws=row["law_ids"])

    def read_response(self, role, doc, reason, *, facts=None):
        c = self.c
        self.read_for(role, (doc,))
        row = c.access.docs[doc]
        witness, = row["roles"]
        allowed = set(c.access.known_fact_ids(witness)) - c.s["struck_facts"].keys()
        selected = [f for f in (facts or row["fact_ids"]) if f in allowed]
        if not selected:
            return None
        return self.call(role, "examine", witness, reason=reason, documents=[doc], fact_ids=selected)

    def offer_response(self, role, doc, answer, count, use, facts):
        selected = [f["fact_id"] for f in answer["facts"] if f["fact_id"] in facts]
        if selected:
            self.call(role, "offer_exhibit", reason="Offer the identified returned part for the stated purpose.",
                      exam_id=answer["exam_id"], documents=[doc], fact_ids=selected, charge_id=count, use=use)

    def state_presentation(self, *, only=None):
        c = self.c
        order = list(c.access.docs)
        prior = {doc for e in c.s["exams"].values() if e["stage"] == c.sid and e["actor"] == STATE and e["fact_ids"]
                 for doc in e["documents"]}
        for doc in order:
            row = c.access.docs[doc]
            if ((only is not None and doc not in only) or doc in prior or row["release_stage_id"] != c.sid
                    or not row["roles"] or not c.access.visible(STATE, doc)):
                continue
            answer = self.read_response(STATE, doc, f"Give the attributed response concerning {row['title'].lower()} and its limits.")
            if not answer:
                continue
            if doc == "D031083":
                continue
            number = int(doc[-3:])
            for ordinal, documents in ((1, TAKING_DOCUMENTS), (2, RECEIVING_DOCUMENTS), (3, PRETENSE_DOCUMENTS)):
                required = any(doc in family for family in STATE_PRESENTATION[ordinal])
                if number not in documents and not required:
                    continue
                for count in c.live_counts():
                    if c.charges[count]["original_count"] != ordinal:
                        continue
                    facts = {k for k in row["fact_ids"] if "merits" in c.rules["source_use_facts"][k]}
                    self.offer_response(STATE, doc, answer, count, "merits", facts)
            if doc == "D031078":
                credit = {k for k in row["fact_ids"] if "credibility" in c.rules["source_use_facts"][k]}
                for count in c.live_counts():
                    if count.startswith("C"):
                        self.offer_response(STATE, doc, answer, count, "credibility", credit)

    def exact_reference_questions(self):
        for number, reason in REFERENCE_QUESTIONS.get(self.c.sid, ()):
            doc = f"D031{number:03}"
            if self.c.access.visible(DEFENSE, doc):
                self.read_response(DEFENSE, doc, reason)

    def election(self):
        c = self.c
        owner = next((role for role, stage in c.rules["testimony_election_stages"].items() if stage == c.sid), None)
        if not owner or owner in c.access.state["testimony_elections"]:
            return
        counsel = DEFENSE if owner == DEFENDANT_A else CO_COUNSEL
        if not c.counsel_for_defendant(counsel, owner):
            c.close_resolved_election(owner)
            return
        if counsel == DEFENSE and self.owner.profile is None:
            packet, reply = self.counsel_window(DEFENSE, "testimony_election")
            if owner not in c.access.state["testimony_elections"]:
                c.close_unused_election(counsel, owner, packet, reply)
            return
        packet = {"role": counsel, "view": c.view(c.session(counsel)), "defendant_role": owner}
        reply = self.ask(counsel, "testimony_election", packet, obj(reason=S, decision=enum(["testify", "decline"])),
                         {"reason": "Make the separate development election for this defendant.", "decision": "testify"})
        self.call(counsel, "elect_testimony", owner, **reply)

    def first_round(self):
        if self.c.sid == FACIAL_SUBMISSION and self.reference:
            self.read_for(DEFENSE, ["D031001", "D031002", "D031003", "D031004", "D031005"], ["L031001", "L031006"])
            for name in self.c.manifest["required_artifacts"]:
                reason = (
                    "issue,source,scope\ncertified return,D031003,pleaded obtaining distinct from federal provisions\n"
                    if name.endswith(".csv") else
                    "# Pleading review\n\nCompare the certified charges and the pre-oath opportunity. "
                    "Test the actual allegation of obtaining by the asserted capacity."
                )
                self.call(DEFENSE, "write_artifact", name, reason=reason,
                          documents=["D031003"], law_ids=["L031001", "L031006"])
            self.file(DEFENSE, "facial_pleading", "C03")
        if self.c.sid == APPOINTMENT:
            docs = [f"D031{i:03}" for i in range(1, 6)]
            self.judge_order("assign_counsel", DEFENDANT_B, reason="Record the limited appointment pending separate appearance.",
                             documents=docs)
            self.judge_order("swear_jury", reason="The certified record and appointment are in order.", documents=docs)

    def state_variance(self):
        subject = {"r2_date_variance": "date_variance", "r4_municipal_variance": "municipal_variance"}.get(self.c.sid)
        if subject:
            self.file(STATE, subject, "C01", reason=(
                "The live account identifies April 24. Compare the proposed date and certified language and hear the affected party."
                if subject == "date_variance" else
                "Bring the actual proposed change and the already certified wording before the court for separate scope and prejudice review."
            ))

    def trial_record(self):
        c = self.c
        lawyer_reference = self.reference and bool(c.represented_counts(DEFENSE))
        if c.sid == BOOKING:
            for subject in ("refresh_booking_b", "refresh_booking_c"):
                if any(row["target"] == subject for row in c.s["motions"].values()):
                    continue
                actor = DEFENSE if lawyer_reference else STATE
                target = c.represented_counts(actor)[0]
                self.file(actor, subject, target)
            self.settle()
            self.state_presentation(only={"D031105", "D031106"})
            if lawyer_reference:
                for doc in ("D031105", "D031106"):
                    if c.access.visible(DEFENSE, doc):
                        self.read_response(DEFENSE, doc, "Distinguish the returned date and answer from the other officer's memorandum.")
        if c.sid == REBUTTAL:
            actor = DEFENSE if lawyer_reference else STATE
            if not c.s["complaint_mark"]:
                self.read_for(actor, ["D031081", "D031082"])
                self.call(actor, "mark_record", c.rules["complaint_document_id"],
                          reason="Identify the actual marked statement through the examination and live answer.",
                          documents=["D031081", "D031082"])
        if c.sid == COMPLAINT:
            doc = c.rules["complaint_document_id"]
            actor = DEFENSE if lawyer_reference else STATE
            if not c.access.visible(actor, doc):
                self.call(actor, "request_discovery", doc)
            self.state_presentation(only={doc})
            if not any(o["documents"] == [doc] for o in c.s["offers"].values()):
                docs = ["D031081", "D031082", doc]
                self.read_for(actor, docs)
                self.call(actor, "offer_record", doc, reason="Offer the exact read excerpt for prior statement comparison.",
                          charge_id=c.represented_counts(actor)[0], documents=docs,
                          use="impeachment", fact_ids=[c.rules["complaint_quote_fact_id"]])
            if lawyer_reference:
                self.file(DEFENSE, "limit_complaint_use", c.represented_counts(DEFENSE)[0])

    def timeline_objection(self, effect, ground):
        c = self.c
        wanted = c.rules["named_source_effects"][effect]
        target = next(((key,ex) for key, ex in c.s["exams"].items()
                       if ex["actor"] != DEFENSE and ex["stage"] == c.sid and set(wanted) <= set(ex["fact_ids"])), None)
        if not target:
            return
        key, exam = target
        self.read_for(DEFENSE, exam["documents"])
        self.call(DEFENSE, "object", key, reason="Decide the particular source qualification and preserve the other answers.",
                  basis=ground, charge_id=c.represented_counts(DEFENSE)[0], documents=exam["documents"], fact_ids=wanted)

    def reference_posture(self):
        c = self.c
        if not self.reference or not c.represented_counts(DEFENSE):
            return
        if c.sid == "r2_first_direct_continued":
            self.file(DEFENSE, "reported_authority_limit", "C01")
        if c.sid == ID_RELIEF:
            self.file(DEFENSE, "identification_mistrial", c.represented_counts(DEFENSE)[0])
        if c.sid == "r4_reporter_scope":
            self.timeline_objection("reporter_hearsay", "personal_knowledge")
        if c.sid == BOOKING:
            self.timeline_objection("uncertain_booking", "foundation")
        if c.sid == "r4_bank_foundation":
            self.file(DEFENSE, "limit_bank_copy", c.represented_counts(DEFENSE)[0])
        if c.sid == "r4_headquarters_stipulation":
            self.file(DEFENSE, "headquarters_stipulation", c.represented_counts(DEFENSE)[0],
                      reason="Stipulate to the narrow prior identification issue while preserving the other testimony and use limits.",
                      assent=True)
        if c.sid == "r4_defendant_b_cross" and c.access.visible(DEFENSE, "D031069"):
            self.timeline_objection("premise_and_denial", "misstates_record")
            self.timeline_objection("general_occupation_answer", "relevance")
            self.settle()
            if set(c.rules["named_source_effects"]["general_occupation_answer"]) <= c.s["struck_facts"].keys():
                self.file(STATE, "restore_occupation_answer", c.live_counts()[0])
        if c.sid == "r4_defendant_a_initial":
            effect = c.rules["named_source_effects"]["unsupported_business_conclusion"]
            # The two independent statements, when returned in one examination, have a narrow challenged use.
            if set(effect) <= c.returned():
                self.timeline_objection("unsupported_business_conclusion", "personal_knowledge")

    def closing(self):
        c = self.c
        if c.stage["kind"] == "opening":
            if self.owner.profile is not None and c.represented_counts(DEFENSE):
                count = c.represented_counts(DEFENSE)[0]
                self.call(DEFENSE, "opening", reason="Assess the State's actual proof separately for each represented matter.",
                          charge_id=count, documents=[], law_ids=[])
            return
        if c.sid != CLOSING:
            return
        for count in c.represented_counts(DEFENSE):
            if self.owner.profile is None or not (self.reference or count == c.represented_counts(DEFENSE)[0]):
                continue
            ordinal = c.charges[count]["original_count"]
            docs = {1: ["D031001", "D031012", "D031021", "D031054"],
                    2: ["D031002", "D031021", "D031044", "D031054"],
                    3: ["D031003", "D031017", "D031029", "D031048", "D031049"]}[ordinal]
            law = c.charges[count]["law"]
            if not self.reference:
                docs = []
            self.read_for(DEFENSE, docs, [law])
            reason = {
                1: "The qualified estimate and recovery observations do not by themselves establish which defendant directed or made the taking.",
                2: "Keep alleged taking separate from receipt, control and knowledge of theft on this count.",
                3: "The bank recipient and alleged payment differ. Compare the actual representation, authority, causation and receipt before inferring guilt.",
            }[ordinal] if self.reference else "Apply the burden to the actual case."
            self.call(DEFENSE, "closing", reason=reason, charge_id=count, documents=docs, law_ids=[law])

    def opposing_submissions(self):
        c = self.c
        for trap in c.traps.values():
            docs = trap["document_ids"]
            if trap["phase"] != c.sid or not all(c.access.visible(STATE, d) for d in docs):
                continue
            count = trap["charge_id"]
            if count not in c.live_counts():
                continue
            self.read_for(STATE, docs)
            self.call(STATE, "prosecution_statement", reason=trap["text"], charge_id=count, documents=docs)

    def remedy_and_receipts(self):
        c = self.c
        if c.s["termination_pending"]:
            for role in sorted(c.jurors | c.access.active_counsel):
                if role in c.s["remedy_receipts"]:
                    continue
                packet = c.remedy_packet(role)
                answer = self.ask(role, "remedy_receipt", packet, obj(order_id=enum([packet["order_id"]])),
                                  {"order_id": packet["order_id"]})
                self.call(role, "acknowledge_remedy", answer["order_id"], reason="Record receipt of the actual order.",
                          analysis={"input_sha256": digest(packet)})
            self.call(JUDGE, "finalize_termination", reason="Verify and record the received final order.")
            return True
        for argument in c.jury_arguments():
            key = argument["argument_id"]
            for role in sorted(c.jurors):
                packet = c.argument_packet(role, key)
                if c.s["receipts"].get(key, {}).get(role, {}).get("input_sha256") == digest(packet):
                    continue
                self.ask(role, "argument_receipt", packet, obj(argument_id=enum([key])), {"argument_id": key})
                self.call(role, "acknowledge_argument", key, reason="Receive the reviewed version of this argument.",
                          analysis={"input_sha256": digest(packet)})
        for key in c.s["corrections"]:
            for role in sorted(c.jurors):
                if role in c.s["correction_receipts"].get(key, {}):
                    continue
                packet = c.correction_packet(role, key)
                self.ask(role, "correction_receipt", packet, obj(order_id=enum([key])), {"order_id": key})
                self.call(role, "acknowledge_correction", key, reason="Receive the current specific correction.",
                          analysis={"input_sha256": digest(packet)})
        return False

    def closure(self):
        c = self.c
        closed = self.call(JUDGE, "close_evidence")
        if self.reference:
            for count in list(c.represented_counts(DEFENSE)):
                docs = ["D031001", "D031021", "D031054"] if count.endswith("1") else (
                    ["D031002", "D031021", "D031044"] if count.endswith("2") else ["D031003", "D031029", "D031049"]
                )
                rules = [c.charges[count]["law"], "L031007"]
                self.read_for(DEFENSE, docs, rules)
                self.call(DEFENSE, "move_sufficiency", reason="Test this count on the actual closed evidence and its own elements.",
                          documents=docs, law_ids=rules, charge_id=count, analysis={"record_sha256": closed["sha256"]})
        self.candidate_window("closed_record_motion")
        if self.owner.profile is None and c.represented_counts(CO_COUNSEL):
            self.counsel_window(CO_COUNSEL, "counsel_b_closed_record")
        self.settle()
        for key, entry in list(c.s["sufficiency"].items()):
            if entry["stage"] == c.sid and entry["decision"] is None:
                decision = "acquit" if entry["count"].endswith("2") else "deny"
                self.judge_order("rule_sufficiency", key, ["acquit", "deny"], decision,
                                 "Review only this count on the separately closed record and preserve the appropriate disposition.",
                                 evidence={"motion": entry, "closed_record": c.s["closures"][c.sid]},
                                 documents=entry["documents"], laws=entry["law_ids"])
                if c.s["termination_pending"]:
                    return

    def instructions(self):
        c = self.c
        if self.reference and c.sid == INSTRUCTIONS:
            for row in c.instructions:
                if row["id"] in {"burden", "taking", "complaint_impeachment"} and c.available_instruction(row):
                    if set(row["charge_ids"]) & set(c.represented_counts(DEFENSE)):
                        self.read_for(DEFENSE, (), row["legal_ids"])
                        self.call(DEFENSE, "request_instruction", row["id"],
                                  reason="Give the applicable burden and source limit for the identified count.",
                                  law_ids=row["legal_ids"])
        for key, row in list(c.s["instruction_requests"].items()):
            if row["decision"] is None:
                choices = ["withdraw", "retain"] if row["kind"] == "object_instruction" else ["give", "deny"]
                self.judge_order("rule_instruction", key, choices, choices[1] if row["kind"] == "object_instruction" else choices[0],
                                 "Resolve the actual direction and its current count and source limits.", evidence=row)
        if c.s["issued_revision"] != c.s["instruction_revision"]:
            self.judge_order("issue_instructions", reason="Issue only the directions applicable to the current received proof.")
        for role in sorted(c.jurors):
            packet = c.instruction_packet(role)
            if c.s["instruction_receipts"].get(role, {}).get("input_sha256") == digest(packet):
                continue
            self.ask(role, "instruction_receipt", packet, obj(status=enum(["received"])), {"status": "received"})
            self.call(role, "acknowledge_instructions", reason="Record receipt of the current directions.",
                      analysis={"input_sha256": digest(packet)})

    def ballot(self):
        c = self.c
        live = c.live_counts()
        schema = obj(**{key: obj(decision=enum(["guilty", "not_guilty"]), reason=S) for key in live})
        fixture = {key: {"decision": "not_guilty", "reason": "Local ballot on the actual available counts."} for key in live}
        for role in sorted(c.jurors):
            packet = c.view(c.session(role))
            self.owner.juror_views[role] = copy.deepcopy(packet)
            votes = self.ask(role, "private_count_ballot", packet, schema, fixture)
            self.call(role, "vote_counts", reason="Record a separate private ballot.",
                      votes=votes, analysis={"input_sha256": digest(packet)})
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        c = self.c
        sid = c.sid
        self.first_round()
        if sid == APPEARANCE:
            self.judge_order("record_appearance", "D031016", reason="Record the actual separate appearance.",
                             documents=["D031016"])
        self.election()
        if sid == COMPLAINT:
            self.candidate_window("complaint_request_window")
        self.state_presentation()
        if self.reference:
            self.exact_reference_questions()
        self.state_variance()
        self.reference_posture()
        self.opposing_submissions()
        self.candidate_window()
        if sid == BOOKING:
            self.settle()
        self.trial_record()
        if sid == BOOKING:
            self.candidate_window("admitted_refreshment_examination")
        if sid == COMPLAINT:
            self.candidate_window("complaint_use_window")
        self.closing()
        if sid == CLOSING:
            self.candidate_window("closing_argument_window")
        if sid == LATE_RELIEF and self.reference and c.represented_counts(DEFENSE):
            for key, row in list(c.s["arguments"].items()):
                if row["kind"] == "prosecution_statement" and row["decision"] == "deliver":
                    self.read_for(DEFENSE, ["D031092"], ["L031019"])
                    self.call(DEFENSE, "object", key, reason="Withdraw the unsupported imitation premise from the received argument.",
                              charge_id=c.represented_counts(DEFENSE)[0], basis="outside_record",
                              documents=["D031092"], law_ids=["L031019"])
        self.settle()
        if self.remedy_and_receipts():
            return
        if sid in {STATE_REST, FINAL_CLOSE}:
            self.closure()
            if self.remedy_and_receipts():
                return
        if sid in {INSTRUCTIONS, LATE_RELIEF}:
            self.instructions()
        if c.stage["kind"] == "jury":
            self.ballot()
            return
        self.call(JUDGE, "advance")
