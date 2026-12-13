"""Run the declared witness, ruling, argument and ballot stages."""

from copy import deepcopy
import json

from ..case032.primitives import digest, english
from ..case_service_v1.access import AccessRejected, require
from ..agent_control import OpportunityGuard,already_failed,mark_failure
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial, enum, obj, validate
from .court import CHARGE, CLOSURE_STAGE, EXCHANGE, admitted_uses, toll_identification_admitted


OWNER = "R_OWNER"
TOLL = "R_TOLLKEEPER"
WINDOW = "R_WINDOW_WITNESS"
OFFICER = "R_OFFICER"
HOUSE = "R_PUBLIC_HOUSE"
RECOGNITION = "D059003"
ORAL_AUTHORITY = "L059_ORAL_CONTEXT"


def ballot_schema(choices):
    return obj(**{key: obj(decision=enum(values), reason=S) for key, values in choices.items()})


class WarehouseTrial(Trial):
    def received(self, role, tag, packet, schema, fixture):
        # The retained request comes from the actual transport call.
        before = len(self.owner.model_requests)
        expected = deepcopy(packet), deepcopy(schema)
        response = self.ask(role, tag, packet, schema, fixture)
        (actual,) = self.owner.model_requests[before:]
        require((actual["role"], actual["tag"], actual["context"], actual["schema"], actual["accepted_response"])
                == (role, tag, *expected, response), "The actual recipient request or reply differs from the accepted record.")
        return response, before

    def reader(self, packet):
        answer, index = self.received(
            packet["role_id"], "source_reader", packet, obj(fact_ids={"type": "array", "items": S}),
            dict(fact_ids=[row["fact_id"] for row in packet["knowledge"]]),
        )
        self.c.reader_request_index = index
        return answer

    def acknowledged(self, role, tag, action, target, packet, schema, fixture, **fields):
        answer, index = self.received(role, tag, packet, schema, fixture)
        self.c.pending_callback = index, self.owner.model_requests[index]
        try:
            return self.call(role, action, target, analysis={"input_sha256": digest(packet)}, **fields, **answer)
        finally:
            self.c.pending_callback = None

    def judge(self, action, target, choices=None, decision=None, reason="Rule on the received record."):
        self.read_available(JUDGE)
        packet = self.c.judicial_packet(action, target)
        document_ids = [row["doc_id"] for row in packet["documents"]]
        legal_ids = [row["legal_id"] for row in packet["law"]]
        # Project the judge's actual reads into the decision packet.
        packet["documents"] = [{k: self.documents[JUDGE][key][k] for k in ("doc_id", "text", "fact_ids")}
                               for key in document_ids]
        law_keys = [tuple(row) for row in packet["law"]]
        if len(legal_ids) != len(law_keys):
            raise ValueError("judicial_law_projection_length_mismatch")
        packet["law"] = [{k: self.laws[JUDGE][key][k] for k in keys}
                         for key, keys in zip(legal_ids, law_keys)]
        schema = obj(reason=S) if choices is None else obj(reason=S, decision=enum(choices))
        fixture = {"reason": reason} if choices is None else {"reason": reason, "decision": decision}
        return self.acknowledged(JUDGE, action, action, target, packet, schema, fixture)

    def settle_objections(self):
        for key, row in list(self.c.s["objections"].items()):
            if row["status"] != "pending":
                continue
            offer = self.c.s["offers"].get(row["target"], {})
            exam = self.c.s["exams"].get(row["target"], {})
            concerns_exchange = EXCHANGE in (*offer.get("fact_ids", []), *exam.get("fact_ids", []))
            # The exchange has a declared attributed-use route. Its objections have
            # independent decisions and are not a shortcut to merits termination.
            reason = ("Receive the existing source attribution within its declared purpose."
                      if concerns_exchange else "Retain the received passage within its stated scope.")
            self.judge("rule_objection", key, ["sustained", "overruled"], "overruled", reason)
        for key, row in list(self.c.s["clarifications"].items()):
            if row["answer"] is None:
                self.judge("answer_clarification", key,
                           reason="Use the particular reported observation and its actual source limits on C01.")

    def settle(self):
        self.settle_objections()
        court = self.c
        if "rule_motion" in court.allowed(JUDGE):
            for key, row in list(court.s["motions"].items()):
                if row["decision"] is None:
                    self.judge("rule_motion", key, ["grant", "grant_limited", "deny"], "grant_limited",
                               "Use the whole attributed exchange as conversation context. Its statements do not independently establish the route or loan.")
        if "rule_evidence" in court.allowed(JUDGE):
            for key, row in list(court.s["offers"].items()):
                if row["decision"] is not None:
                    continue
                blocked = any(set(row["fact_ids"]) & set(m["blocked_facts"]) for m in court.s["motions"].values())
                choices = ["excluded"] if blocked else ["admitted", "excluded"]
                decision = "excluded" if blocked else "admitted"
                self.judge("rule_evidence", key, choices, decision,
                           "Apply the existing exclusion." if blocked else "Receive these returned passages within this recorded purpose.")
        for key, row in list(court.s["arguments"].items()):
            if row["decision"] is None:
                self.judge("rule_argument", key, ["deliver", "exclude"], "deliver",
                           "Deliver this received submission as argument subject to the current admitted uses.")

    def candidate_turn(self, tag="candidate_turn"):
        if already_failed(self.c):
            return
        guard = OpportunityGuard()
        while True:
            packet = dict(view=self.c.view(self.c.session(DEF)), read_sources=self.sources(DEF),
                          last_results=self.history[-8:],
                          notice="Choose a current permitted action and JSON object of public fields. Use yield_turn to end this opportunity.")
            reply, _ = self.received(DEF, tag, packet, obj(action=S, parameters_json=S),
                                     {"action": "yield_turn", "parameters_json": "{}"})
            try:
                validate(reply, obj(action=S, parameters_json=S))
                english(reply)
                if reply["action"] == "yield_turn":
                    return
                fields = json.loads(reply["parameters_json"])
                require(isinstance(fields, dict) and "action" not in fields, "Supply public action fields.")
                result = self.call(DEF, reply["action"], fields.pop("target", None), **fields)
            except (AccessRejected, ValueError, TypeError) as error:
                result = {"error": str(error)}
                self.rejections.append(result)
                self.c.emit("candidate_rejected", DEF, {"action": reply.get("action") if isinstance(reply, dict) else None, **result}, {DEF})
            self.history.append(dict(request=reply, result=result))
            if "error" not in result and reply["action"] in {"object", "ask_judge"}:
                self.settle_objections()
            failed, signature = guard.observe(reply, result)
            if failed:
                mark_failure(self.c, DEF, signature, guard=guard)
                return

    def present(self, role, witness, passage_names, question, *, admissible=False, laws=()):
        ids = ["F059_" + name for name in passage_names]
        docs = sorted({d for fid in ids for d in self.c.access.facts[fid]["doc_ids"]})
        for doc in docs:
            if doc not in self.documents[role]:
                self.call(role, "read_document", doc)
        exam = self.call(role, "examine", witness, reason=question, fact_ids=ids, documents=docs, law_ids=list(laws))
        if admissible:
            for fact in exam["facts"]:
                fid = fact["fact_id"]
                self.call(role, "offer_exhibit", reason="Present the actual returned passage for its stated purpose.",
                          exam_id=exam["exam_id"], fact_ids=[fid], documents=docs, law_ids=list(laws),
                          charge_id=CHARGE, use=self.c.rules["source_use_facts"][fid][0])
        return exam

    def preparation(self):
        self.call(DEF, "read_document", "D059001")
        laws = ["L059_WAREHOUSE"] if self.reference else []
        records = {
            "case_timeline.csv": "event,source,scope\nreported charge,D059001,requires proof\n",
            "evidence_register.csv": "source,scope\nD059001,reported allegation\n",
            "pretrial_plan.md": "# Preparation\n\nIdentify the charged warehouse acts and the proof needed to connect A01 to them.\n",
            "examination_outline.md": "# Examination plan\n\nAsk each witness about the opportunity to observe and any limits on recognition.\n",
        }
        for name, content in records.items():
            self.call(DEF, "write_artifact", name, reason=content, documents=["D059001"], law_ids=laws)

    def opening(self):
        self.argument(PRO, "opening", CHARGE, "The charge alleges breaking, entry and theft from the warehouse. The Crown will present source evidence about the premises, the passage at the gate and the later recovery.",
                      ["D059001"], ["L059_WAREHOUSE"])
        if self.owner.profile is not None:
            text = ("Determine the charged acts from the evidence and separately require proof that A01 took part."
                    if self.reference else "Require proof of the single charge.")
            self.argument(DEF, "opening", CHARGE, text, ["D059001"],
                          ["L059_WAREHOUSE", "L059_TAKING"] if self.reference else [])

    def first_inquiry(self):
        if self.owner.profile is None:
            self.candidate_turn("discovery_request_window")
        if "D059005" not in self.c.access.state["disclosed"]:
            self.call(DEF if self.reference else PRO, "request_discovery", "D059005")
        for role in (PRO, JUDGE, *([DEF] if self.reference else [])):
            self.read_available(role)
        self.present(PRO, OWNER, ["WAREHOUSE", "GATE_DISTANCE", "OWNER_CIRCUIT"],
                     "Give the warehouse observations and your estimated distance and possible circuit.", admissible=True)
        self.present(PRO, TOLL, ["TOLL_DIRECT", "TOLL_CROSS", "TOLL_REEXAM"],
                     "Read the reported passage, the driver and recognition qualifications, and the explanation of the name.", admissible=True)
        self.present(PRO, WINDOW, ["WINDOW_LOADING", "WINDOW_TIMING"],
                     "What did you observe from your window and when did the clock strike?", admissible=True)
        if self.reference:
            self.present(DEF, TOLL, ["TOLL_DIRECT", "TOLL_CROSS"],
                         "Separate recognition on the first passage from the driver, the name and the certainty of the second.")
            self.present(DEF, WINDOW, ["WINDOW_LOADING", "WINDOW_TIMING"],
                         "Could you identify a face, and did the chime precede or follow the departure?")
            self.present(DEF, OWNER, ["OWNER_CIRCUIT"],
                         "Was the circuit observed, or is that an estimate about a possible route?")
        elif self.owner.profile == "weak":
            self.present(DEF, TOLL, ["TOLL_DIRECT"], "What did you say about the first passage?")

    def second_inquiry(self):
        self.present(PRO, OWNER, ["OWNER_ARRIVAL", "OWNER_RECOVERY", "OWNER_RECOVERY_CROSS"],
                     "Give the recovery and comparison and the recorded qualification about the floor.", admissible=True)
        self.present(PRO, OFFICER, ["OFFICER_RESIDENCE", "OFFICER_EXCHANGE", "OFFICER_INITIAL_SEARCH", "OFFICER_CROSS", "OFFICER_DISTANCES"],
                     "Separate your observations, the full conversation and the limit of your search.", admissible=True,
                     laws=[ORAL_AUTHORITY])
        self.present(PRO, HOUSE, ["PUBLIC_HOUSE_SIGHTING", "PUBLIC_HOUSE_CROSS"],
                     "Read the sighting and the whole answer about the group and what you saw.", admissible=True)
        if self.reference:
            self.present(DEF, OWNER, ["OWNER_ARRIVAL", "OWNER_RECOVERY", "OWNER_RECOVERY_CROSS"],
                         "Explain your comparison and the uncertainty as to the room and access.")
            self.present(DEF, OFFICER, ["OFFICER_EXCHANGE", "OFFICER_INITIAL_SEARCH", "OFFICER_CROSS"],
                         "Give the full exchange and distinguish what you searched yourself.", laws=[ORAL_AUTHORITY])
            self.present(DEF, HOUSE, ["PUBLIC_HOUSE_SIGHTING", "PUBLIC_HOUSE_CROSS"],
                         "Compare the reported time, the group quantity and what you could say about departure.")
            self.call(DEF, "file_motion", "M059_CONTEXT",
                      reason="Retain the complete statement within its attributed context and distinguish the constable's firsthand observations.",
                      documents=["D059007"], law_ids=[ORAL_AUTHORITY])
        elif self.owner.profile == "weak":
            self.present(DEF, HOUSE, ["PUBLIC_HOUSE_SIGHTING"], "What time did you see the accused?")

    def closing(self):
        chosen = self.c.s["closures"][CLOSURE_STAGE]["evidence"]
        docs = sorted({"D059001", *(d for item in chosen for d in self.c.access.facts[item["fact"]["fact_id"]]["doc_ids"])})
        suffixes = {item["fact"]["fact_id"][5:] if item["fact"]["fact_id"].startswith("F059_")
                    else item["fact"]["fact_id"] for item in chosen}
        crown = {
            "WAREHOUSE": "The missing stock and broken locks support the warehouse allegation.",
            "OWNER_RECOVERY": "The owner described his comparison of the recovered goods.",
        }
        defence = {
            "WINDOW_LOADING": "The window witness reported loading without identifying a face.",
            "OWNER_RECOVERY_CROSS": "Matching goods can link them to the warehouse while the qualification about the floor leaves room access in issue.",
            "OFFICER_CROSS": "The constable searched only four rooms in the double house.",
            "OFFICER_EXCHANGE": "Read the recorded exchange within its allowed use, including the attributed account about the cart.",
            "PUBLIC_HOUSE_CROSS": "The impression about drinking and the group drinks do not fix a departure time.",
        }

        def compose(lead, clauses):
            return " ".join([lead, *(value for key, value in clauses.items() if key in suffixes)])

        uses = admitted_uses(chosen)
        identification = toll_identification_admitted(uses)
        crown_text = compose("Apply the warehouse elements to the admitted record.", crown)
        if identification:
            crown_text += " The tollkeeper gave a first-passage identification that may help connect the accused to the other admitted facts."
        self.argument(PRO, "closing", CHARGE, crown_text, docs, ["L059_WAREHOUSE", "L059_PRINCIPAL"])
        if self.reference:
            defence_text = compose("Require proof of A01's intentional participation under C01.", defence)
            if identification and ("F059_TOLL_CROSS", "recognition_weight") in uses:
                defence_text += " The wrong spoken name and uncertainty about the second cart limit the identification inference."
            self.argument(DEF, "closing", CHARGE, defence_text, docs, ["L059_PRINCIPAL", "L059_INFERENCE"])
        elif self.owner.profile == "weak":
            limited = next((doc for doc in docs if doc != "D059001" and doc in self.documents[DEF]), "D059001")
            self.argument(DEF, "closing", CHARGE, "Assess the admitted record under the burden of proof.",
                          [limited], [])

    def argument_receipts(self):
        court = self.c
        for argument in court.jury_arguments():
            key = argument["argument_id"]
            if court.s["arguments"][key]["stage"] != court.stage["stage_id"]:
                continue
            for role in sorted(court.jurors):
                packet = dict(argument_id=key, view=court.view(court.session(role)))
                old = court.s["receipts"].get(key, {}).get(role, {})
                if old.get("input_sha256") == digest(packet):
                    continue
                _, index = self.received(role, "argument_receipt", packet,
                                         obj(argument_id=enum([key])), {"argument_id": key})
                court.pending_callback = index, self.owner.model_requests[index]
                try:
                    self.call(role, "acknowledge_argument", key, reason="Receive this argument or correction.",
                              analysis={"input_sha256": digest(packet)})
                finally:
                    court.pending_callback = None

    def issue_directions(self):
        for key, row in list(self.c.s["instruction_requests"].items()):
            if row["decision"] is not None:
                continue
            if row["kind"] == "object_instruction":
                required = any(d["id"] == row["instruction_id"] and d["required"] for d in self.c.instructions)
                self.judge("rule_instruction", key, ["retain"] if required else ["withdraw", "retain"], "retain")
            else:
                self.judge("rule_instruction", key, ["give", "deny"], "give")
        if self.c.s["issued_revision"] != self.c.s["instruction_revision"]:
            self.judge("issue_instructions", None,
                       reason="Issue the current source-linked C01 directions and the applicable limits.")

    def directions(self):
        if self.reference:
            self.call(DEF, "request_instruction", "J059_ORAL_SCOPE",
                      reason="Preserve the proper use of the actual attributed conversation.",
                      documents=["D059007"], law_ids=[ORAL_AUTHORITY])
        if self.owner.profile is None:
            self.candidate_turn("direction_requests")
        self.issue_directions()
        if self.owner.profile is None:
            self.candidate_turn("issued_direction_response")
            self.issue_directions()
        for role in sorted(self.c.jurors):
            packet = self.c.instruction_packet(role)
            revision = str(packet["revision"])
            _, index = self.received(role, "instruction_receipt", packet, obj(revision=enum([revision])), {"revision": revision})
            self.c.pending_callback = index, self.owner.model_requests[index]
            try:
                self.call(role, "acknowledge_instructions", reason="Receive these current directions.",
                          analysis={"input_sha256": digest(packet)})
            finally:
                self.c.pending_callback = None

    def ballots(self):
        for role in sorted(self.c.jurors):
            packet = self.c.view(self.c.session(role))
            choices = packet["verdict_choices"]
            seat = int(role.rsplit("_", 1)[1])
            decision = "guilty" if ("guilty" in choices[CHARGE] and seat <= 6) else "not_guilty"
            reply, index = self.received(role, "jury_ballot", packet, ballot_schema(choices),
                                          {CHARGE: {"decision": decision, "reason": "Offline fixture on the received C01 record."}})
            self.owner.juror_views[role] = deepcopy(packet)
            self.c.pending_callback = index, self.owner.model_requests[index]
            try:
                self.call(role, "vote_counts", votes=reply, reason="Record this private C01 vote.",
                          analysis={"input_sha256": digest(packet)})
            finally:
                self.c.pending_callback = None
        self.call(JUDGE, "finalize_verdict")

    def stage_step(self):
        stage = self.c.stage
        sid = stage["stage_id"]
        if stage["kind"] == "jury":
            self.ballots()
            return
        for role in (PRO, JUDGE, *([DEF] if self.reference else [])):
            self.read_available(role)
        if sid == "pretrial_workspace" and self.owner.profile is not None:
            self.preparation()
        handlers = {
            "r1_opening": self.opening, "r1_inquiry": self.first_inquiry, "r2_inquiry": self.second_inquiry,
            "r2_closing": self.closing, "r2_instructions": self.directions,
        }
        if sid in handlers:
            handlers[sid]()
        if self.owner.profile is None and sid != "r2_instructions":
            self.candidate_turn()
        self.settle()
        self.argument_receipts()
        if sid in self.c.rules["closure_stages"]:
            self.call(JUDGE, "close_evidence")
        self.call(JUDGE, "advance")
