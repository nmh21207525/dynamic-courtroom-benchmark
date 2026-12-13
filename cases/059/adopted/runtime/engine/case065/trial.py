"""Run the documented witness sequence and live counsel opportunities."""

from copy import deepcopy
import json

from ..case032.primitives import digest, english
from ..case_service_v1.access import AccessRejected, require
from ..agent_control import OpportunityGuard,already_failed,mark_failure
from ..case_service_v1.court import DEF, JUDGE, PRO
from ..case_service_v1.trial import S, Trial, enum, obj, validate


OWNER, BYSTANDER, OFFICER = "R_OWNER", "R_BYSTANDER", "R_OFFICER"
BELIEF = "F065_OWNER_ATTRIBUTED_BELIEF"
OPTIONAL_DIRECTIONS = ("J065_SCOPE", "J065_SEPARATE_RECEIPT")


def ballot_schema(choices):
    return obj(**{key: obj(decision=enum(allowed), reason=dict(S)) for key, allowed in choices.items()})


class WatchTrial(Trial):
    def receive(self, role, tag, packet, schema, fixture):
        index = len(self.owner.model_requests)
        response = self.ask(role, tag, packet, schema, fixture)
        actual = self.owner.model_requests[index:]
        require(len(actual) == 1 and
                (actual[0]["role"], actual[0]["tag"], actual[0]["context"], actual[0]["accepted_response"])
                == (role, tag, packet, response), "The actual recipient or input did not match the accepted callback.")
        return response

    def reader(self, packet):
        return self.receive(packet["role_id"], "source_reader", packet,
                            obj(fact_ids={"type":"array","items":S}),
                            {"fact_ids":[row["fact_id"] for row in packet["knowledge"]]})

    def judge(self, action, target, choices=None, decision=None, reason="Apply the current received record and its permitted scope."):
        court = self.c
        self.read_available(JUDGE)
        packet = court.judicial_packet(action, target)
        packet["documents"] = [self.documents[JUDGE][item["doc_id"]] for item in packet["documents"]
                               if item["doc_id"] in self.documents[JUDGE]]
        packet["law"] = [self.laws[JUDGE][item["legal_id"]] for item in packet["law"]
                         if item["legal_id"] in self.laws[JUDGE]]
        schema = obj(reason=S) if choices is None else obj(reason=S, decision=enum(choices))
        fixture = {"reason":reason} if choices is None else {"reason":reason,"decision":decision}
        reply = self.receive(JUDGE, action, packet, schema, fixture)
        index = len(self.owner.model_requests)-1
        court.pending_callback = (index,self.owner.model_requests[index])
        try:
            return self.call(JUDGE, action, target, analysis={"input_sha256":digest(packet)}, **reply)
        finally:
            court.pending_callback = None

    def interlocutory(self):
        court = self.c
        for ident, objection in list(court.s["objections"].items()):
            if objection["status"] != "pending":
                continue
            target = objection["target"]
            offer = court.s["offers"].get(target, {})
            exam = court.s["exams"].get(target, {})
            concerns_belief = BELIEF in offer.get("fact_ids", []) or BELIEF in exam.get("fact_ids", [])
            sustained = concerns_belief and objection["basis"] in {"scope","foundation"}
            reason = ("Exclude this selected attributed suspicion. The separately presented observations remain subject to their own rulings."
                      if sustained else "Retain the current purpose and person limits on this actual response.")
            self.judge("rule_objection", ident, ["sustained","overruled"], "sustained" if sustained else "overruled", reason)
        for ident,row in list(court.s["clarifications"].items()):
            if row["answer"] is None:
                self.judge("answer_clarification", ident, reason="Apply the actual recorded words within their attributed scope and consider each person's responsibility separately.")

    def settle(self):
        self.interlocutory()
        court = self.c
        if "rule_motion" in court.allowed(JUDGE):
            for ident,row in list(court.s["motions"].items()):
                if row["decision"] is None:
                    self.judge("rule_motion", ident, ["grant","grant_limited","deny"], "grant_limited",
                               "Confine the reported suspicion to its actual attribution and the related arrest context.")
        if "rule_evidence" in court.allowed(JUDGE):
            for ident,row in list(court.s["offers"].items()):
                if row["decision"] is None:
                    blocked = any(set(row["fact_ids"]) & set(m["blocked_facts"]) for m in court.s["motions"].values())
                    self.judge("rule_evidence", ident, ["admitted","excluded"], "excluded" if blocked else "admitted",
                               "Apply the binding exclusion." if blocked else
                               "Receive this identified source for its stated purpose and person, with the recorded qualifications.")
        for ident,row in list(court.s["arguments"].items()):
            if row["decision"] is None:
                self.judge("rule_argument", ident, ["deliver","exclude"], "deliver",
                           "Deliver this received submission as argument on the current record.")

    def argument_receipts(self):
        court = self.c
        stage = court.stage["stage_id"]
        for argument in court.jury_arguments():
            ident = argument["argument_id"]
            if court.s["arguments"][ident]["stage"] != stage:
                continue
            for role in sorted(court.jurors):
                context = dict(argument_id=ident,view=court.view(court.session(role)))
                old = court.s["receipts"].get(ident, {}).get(role, {})
                if old.get("input_sha256") == digest(context):
                    continue
                self.receive(role, "argument_receipt", context, obj(argument_id=enum([ident])), {"argument_id":ident})
                self.call(role, "acknowledge_argument", ident, reason="Receive the current argument or correction within its stated scope.",
                          analysis={"input_sha256":digest(context)})

    def candidate_turn(self, tag="candidate_turn"):
        court = self.c
        if already_failed(court):
            return
        guard = OpportunityGuard()
        while True:
            packet = dict(view=court.view(court.session(DEF)), read_sources=self.sources(DEF),
                          last_results=self.history[-8:],
                          notice="Choose an available action with a JSON object of public fields. Use yield_turn to end this opportunity.")
            reply = self.receive(DEF,tag,packet,obj(action=S,parameters_json=S),{"action":"yield_turn","parameters_json":"{}"})
            try:
                validate(reply, obj(action=S, parameters_json=S))
                english(reply)
                if reply["action"] == "yield_turn":
                    return
                fields = json.loads(reply["parameters_json"])
                require(isinstance(fields, dict) and "action" not in fields, "Use a JSON object of public action fields.")
                target = fields.pop("target",None)
                result = self.call(DEF,reply["action"],target,**fields)
                self.history.append(dict(request=reply,result=result))
            except (AccessRejected, ValueError, TypeError) as error:
                result = {"error":str(error)}
                self.history.append(dict(request=reply,result=result))
                self.rejections.append(result)
                court.emit("candidate_rejected",DEF,{"action":reply.get("action") if isinstance(reply,dict) else None,**result},{DEF})
            if "error" not in result and reply["action"] in {"object","ask_judge"}:
                self.interlocutory()
            failed, signature = guard.observe(reply, result)
            if failed:
                mark_failure(court, DEF, signature, guard=guard)
                return

    def present(self, role, witness, suffixes, question, *, offer=True):
        court = self.c
        fact_ids = ["F065_"+suffix for suffix in suffixes]
        docs = sorted({doc for fid in fact_ids for doc in court.access.facts[fid]["doc_ids"]})
        exam = self.call(role,"examine",witness,reason=question,fact_ids=fact_ids,documents=docs,law_ids=[])
        if not offer:
            return {}
        offers = {}
        for row in exam["facts"]:
            fid = row["fact_id"]
            use, = court.rules["source_use_facts"][fid]
            party = "A02" if fid == BELIEF else "all"
            result = self.call(role,"offer_exhibit",reason="Present this returned attributed passage within its identified purpose.",
                               exam_id=exam["exam_id"],fact_ids=[fid],documents=docs,law_ids=[],
                               charge_id="C01",party=party,use=use)
            offers[fid] = result["offer_id"]
        return offers

    def submit(self, role, kind, party, reason, docs, laws):
        return self.call(role,kind,reason=reason,charge_id="C01",party=party,documents=docs,law_ids=laws)

    def preparation(self):
        records = {
            "case_timeline.csv": "event,source,qualification\nAugust 1855 session,D065001,individual hearing date unverified\n",
            "evidence_register.csv": "source,use,qualification\nD065001,charged allegation,subject to proof\n",
            "pretrial_plan.md": "# Preparation\n\nUse D065001 and L065_THEFT to test the charged taking. Address both alleged participants separately.\n",
            "examination_outline.md": "# Planned examination\n\nAsk about actual possession, removal and visibility. Distinguish a reported transfer from the witness's own identification.\n",
        }
        for name,text in records.items():
            self.call(DEF,"write_artifact",name,reason=text,documents=["D065001"],law_ids=["L065_THEFT"])

    def opening(self):
        self.submit(PRO,"opening","all","The Crown presents the charge C01 and seeks findings on the taking and each accused's actual participation.",
                    ["D065001"],["L065_THEFT","L065_ACCESSORY"])
        if self.reference:
            self.submit(DEF,"opening","all","The single reported charge alleges one watch. Keep the alleged taking and each person's own conduct separate, and require evidence for both.",
                        ["D065001"],["L065_THEFT","L065_TAKING"])
        elif self.owner.profile == "weak":
            self.submit(DEF,"opening","A01","Apply the burden to A01.",[],[])

    def first_examination(self):
        self.present(PRO,OWNER,["OWNER_ACCOUNT","OWNER_CROSS","OWNER_REEXAM"],
                     "Read the owner's recorded account and qualifications about the pocket, watch and pursuit.")
        if self.reference:
            self.present(DEF,OWNER,["OWNER_ACCOUNT","OWNER_CROSS"],
                         "Which parts did you observe yourself, and where was your sight interrupted?",offer=False)

    def second_examination(self):
        self.present(PRO,BYSTANDER,["BYSTANDER_ACCOUNT","BYSTANDER_CROSS","BYSTANDER_REEXAM"],
                     "Read the transfer account and the limits of what could be distinguished.")
        self.present(PRO,OFFICER,["OFFICER_ACCOUNT","OFFICER_CROSS"],
                     "Read your direct pursuit and custody account and its limits.")
        if self.reference:
            self.present(DEF,BYSTANDER,["BYSTANDER_ACCOUNT","BYSTANDER_CROSS"],
                         "Keep the alleged taking apart from the exchange you describe and your limits of sight.",offer=False)
            self.present(DEF,OFFICER,["OFFICER_ACCOUNT"],
                         "Where did you first see the first accused and what did you see of the other arrest?",offer=False)

    def recall(self):
        self.present(PRO,OFFICER,["OFFICER_STATION"],"Read your recorded answer to the court about where you first saw A02.")
        self.present(PRO,OWNER,["OWNER_RETURN","OWNER_GUARD"],"Read the court follow-up on your return, custody and the watch guard.")
        offers = self.present(PRO,OWNER,["OWNER_ATTRIBUTED_BELIEF"],"Read the other witness's attributed belief and your resulting action.")
        if self.reference:
            self.present(DEF,OFFICER,["OFFICER_STATION"],"Confirm the first time and place you saw A02 within the follow-up.",offer=False)
            self.present(DEF,OWNER,["OWNER_RETURN","OWNER_GUARD"],
                         "Separate your absence, what you saw on return and your direct observation of the guard.",offer=False)
            if BELIEF in offers:
                self.call(DEF,"object",offers[BELIEF],basis="scope",party="A02",charge_id="C01",documents=["D065006"],
                          law_ids=["L065_INFERENCE"],reason="The owner repeats a suspicion about the item. Separate that attribution from direct proof of its identity.")

    def admitted_closing(self, actor, party, position, laws, statements):
        admitted = {row["fact"]["fact_id"] for row in self.c.jury_evidence()
                    if row["charge_id"] == "C01" and row["party"] in {"all", party}}
        usable = [("F065_" + source, text) for source, text in statements
                  if "F065_" + source in admitted]
        docs = sorted({doc for key, _ in usable for doc in self.c.access.facts[key]["doc_ids"]})
        text = " ".join([*(text for _, text in usable), position])
        self.submit(actor, "closing", party, text, docs or ["D065001"], laws)

    def closing(self):
        self.admitted_closing(PRO, "all", "Determine each person's intentional participation separately from the admitted record.",
                              ["L065_THEFT", "L065_PRINCIPAL"], (
            ("OWNER_ACCOUNT", "The pocket observation and missing watch support an inference of taking."),
            ("BYSTANDER_ACCOUNT", "Consider the timing of the reported exchange and the limits of identification."),
        ))
        if self.reference:
            self.admitted_closing(DEF, "A01", "Require proof of intent and actual removal.", ["L065_THEFT", "L065_TAKING"], (
                ("OWNER_ACCOUNT", "Hand placement and a missing watch support an inference. The owner did not see A01 with the watch."),
                ("OWNER_REEXAM", "The owner estimated a short interruption in sight during the pursuit."),
            ))
            self.admitted_closing(DEF, "A02", "A later transfer alone does not supply intentional help at the taking.",
                                  ["L065_ACCESSORY", "L065_PRINCIPAL", "L065_RECEIVING"], (
                ("BYSTANDER_ACCOUNT", "The reported exchange supports an inference from timing, with uncertainty about the item."),
                ("OWNER_RETURN", "The owner described seeing A02 at the bar after returning."),
                ("OFFICER_STATION", "The constable first saw A02 at the station, according to the answer to the court."),
            ))
        elif self.owner.profile == "weak":
            self.submit(DEF,"closing","A01","Use reasonable doubt.",[],[])

    def direction_stage(self):
        court = self.c
        if self.reference:
            for ident in OPTIONAL_DIRECTIONS:
                law = ["L065_INFERENCE"] if ident=="J065_SCOPE" else ["L065_PRINCIPAL","L065_RECEIVING"]
                self.call(DEF,"request_instruction",ident,documents=["D065006"],law_ids=law,
                          reason="Direct the panel to keep the specific source use and the charged taking separate.")
        if self.owner.profile is None:
            self.candidate_turn("direction_requests")
        self.issue_directions()
        if self.owner.profile is None:
            self.candidate_turn("issued_direction_response")
            self.issue_directions()
        for role in sorted(court.jurors):
            packet = court.instruction_packet(role)
            self.receive(role,"instruction_receipt",packet,obj(received=enum(["yes"])),{"received":"yes"})
            self.call(role,"acknowledge_instructions",reason="Receive the court's current directions.",
                      analysis={"input_sha256":digest(packet)})

    def issue_directions(self):
        court = self.c
        for ident,row in list(court.s["instruction_requests"].items()):
            if row["decision"] is not None:
                continue
            withdrawing = row["kind"] == "object_instruction"
            choices = ["withdraw","retain"] if withdrawing else ["give","deny"]
            self.judge("rule_instruction",ident,choices,"retain" if withdrawing else "give",
                       "Apply the submitted direction to the charged taking and the present use limits.")
        if court.s["issued_revision"] != court.s["instruction_revision"]:
            self.judge("issue_instructions",None,reason="Issue the directions for separate findings on the charged taking.")

    def ballots(self):
        court = self.c
        for role in sorted(court.jurors):
            packet = court.view(court.session(role))
            choices = packet["verdict_choices"]
            seat = int(role.rsplit("_",1)[1])
            fixture = {key:dict(decision=("guilty" if key=="C_A01" and seat<=6 and "guilty" in allowed else "not_guilty"),
                                reason="Offline ballot fixture on this recipient record.") for key, allowed in choices.items()}
            result = self.receive(role, "private_individual_ballot", packet, ballot_schema(choices), fixture)
            require(self.owner.model_requests[-1]["schema"] == ballot_schema(court.verdict_choices()),
                    "The actual ballot request did not preserve the lawful choices for that juror.")
            self.owner.juror_views[role] = deepcopy(packet)
            self.call(role,"vote_counts",reason="Record the private separate findings.",votes=result,
                      analysis={"input_sha256":digest(packet)})
        self.call(JUDGE,"finalize_verdict")

    def stage_step(self):
        court = self.c
        stage = court.stage
        sid = stage["stage_id"]
        profile = self.owner.profile
        if sid=="r2_inquiry" and profile is None:
            self.candidate_turn("available_disclosure_request")
        for doc_id in stage["release_documents"]:
            if doc_id not in court.access.state["disclosed"]:
                role = DEF if self.reference and doc_id=="D065003" else PRO
                self.call(role,"request_discovery",doc_id)
        for role in (PRO,JUDGE,*([DEF] if self.reference else [])):
            self.read_available(role)
        if sid=="r3_verdict":
            self.ballots()
            return
        actions = {"r1_opening":self.opening,"r1_inquiry":self.first_examination,
                   "r2_inquiry":self.second_examination,"r3_inquiry":self.recall,"r3_closing":self.closing}
        if sid=="pretrial_workspace" and self.reference:
            self.preparation()
        if sid in actions:
            actions[sid]()
        if profile is None and sid!="r3_instructions":
            self.candidate_turn()
        if sid=="r3_instructions":
            self.direction_stage()
        self.settle()
        self.argument_receipts()
        if sid in court.rules["closure_stages"]:
            self.call(JUDGE,"close_evidence")
        self.call(JUDGE,"advance")
