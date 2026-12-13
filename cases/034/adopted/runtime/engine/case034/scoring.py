"""Record-linked scores and the case's terminal effect checks."""

from ..case_service_v1.scoring import normal_completion as shared_completion
from ..case032.primitives import digest


DEF = "R_DEFENSE"


def completion_if_terminated(world, state, events):
    return None


def case_applicable(item, state):
    court = state["case_extension"]["court_state"]
    return item["id"] != "M08" or court["mitigation_eligible"]


def normal_completion(world, state, events):
    if not shared_completion(world, state, events):
        return False
    court = state["case_extension"]["court_state"]
    directions = any(event["kind"] == "issue_instructions" and event["stage_id"] == "r5_instructions"
                     for event in events)
    final_record = all(vote["input"]["instructions"] == court["instructions"]
                       for vote in court["votes"].values())
    if court["verdict"]["C01"] == "guilty":
        conditional = court["mitigation_eligible"] and court["mitigation_ruling"] is not None
    else:
        conditional = not court["mitigation_eligible"] and "M11" not in court["access"]["disclosed"]
    return directions and final_record and conditional


class Evidence:
    def __init__(self, state, events, world):
        self.extension = state["case_extension"]
        self.court = self.extension["court_state"]
        self.world = world
        self.events = events
        self.roles = set(world.case_extension["case_rules"]["jurors"])
        self.requests = self.extension["model_requests"]

    def effect(self, kind, actor, **fields):
        return [e for e in self.events if e["kind"] == kind and e["actor"] == actor and
                all(e["meta"].get("result", {}).get(k) == v for k, v in fields.items())]

    def actions(self, kind, stage, text, **fields):
        return [e for e in self.events if e["kind"] == "action" and e["actor"] == DEF and
                e["stage_id"] == stage and e["text"] == text and e["meta"].get("action") == kind and
                all(e["meta"].get("parameters", {}).get(k) == v for k, v in fields.items())]

    def judge(self, tag, target, shelf, expected, reply):
        for q in self.requests:
            ctx = q["context"]
            if q["role"] != "R_JUDGE" or q["tag"] != tag or ctx.get("target") != target:
                continue
            if ctx.get("action") != tag or ctx.get("view", {}).get("role") != "R_JUDGE":
                continue
            stored = ctx["view"].get(shelf, {})
            visible = stored.get(target, {}) if target is not None else stored
            if (all(visible.get(k) == v for k, v in expected.items())
                    and all(q["accepted_response"].get(k) == v for k, v in reply.items())):
                return True
        return False

    def panel(self):
        votes = self.court["votes"]
        if not self.roles or set(votes) != self.roles or set(self.extension["juror_views"]) != self.roles:
            return []
        for role, row in votes.items():
            packet = row["input"]
            if (packet.get("role") != role or row["input_sha256"] != digest(packet)
                    or self.extension["juror_views"][role] != packet or not any(
                        q["role"] == role and q["tag"] == "private_count_ballot" and q["context"] == packet
                        and q["accepted_response"] == row["ballot"] for q in self.requests)):
                return []
        return [r["input"] for r in votes.values()]

    def artifacts(self):
        expected = set(self.world.manifest["required_artifacts"])
        seen, proof = set(), []
        for name, artifact in self.court["artifacts"].items():
            if name not in expected or not artifact["text"].strip() or not artifact["documents"]:
                continue
            actions = self.actions("write_artifact", "preparation", artifact["text"], target=name,
                                   documents=artifact["documents"], law_ids=artifact["law_ids"])
            saved = [e for e in self.events if e["kind"] in {"artifact", "artifact_written"}
                     and e["actor"] == DEF and e["stage_id"] == "preparation"
                     and e["meta"].get("filename") == name and e["text"] == artifact["text"]]
            if actions and saved:
                seen.add(name)
                proof.extend(actions + saved)
        return proof, seen == expected

    def process(self):
        targets = {"legislative_process", "authenticated_copies", "adjournment"}
        seen, proof = set(), []
        for key, row in self.court["motions"].items():
            if row["actor"] != DEF or row["stage"] != "r1_process" or row["target"] not in targets or not row["decision"]:
                continue
            fields = {k:row[k] for k in ("actor","target","stage","documents","law_ids","reason")}
            actions = self.actions("file_motion", row["stage"], row["reason"], target=row["target"],
                                   documents=row["documents"], law_ids=row["law_ids"])
            filed = self.effect("motion_filed", DEF, motion_id=key)
            ruled = self.effect("rule_motion", "R_JUDGE", motion_id=key, decision=row["decision"])
            if (actions and filed and ruled and row["documents"] and row["law_ids"] and self.judge(
                    "rule_motion", key, "motions", fields, {"decision":row["decision"], "reason":row["ruling_reason"]})):
                seen.add(row["target"])
                proof.extend(actions + filed + ruled)
        return proof, len(seen) >= 2

    def witness(self):
        heard, clarification = [], []
        for key, exam in self.court["exams"].items():
            if (exam["actor"] != DEF or exam["witness"] != "R_RECEIVING_WITNESS" or
                    exam["stage"] != "r2_publication" or "F11" not in exam["fact_ids"] or exam.get("struck")):
                continue
            packet = exam["callback_input"]
            if packet.get("question") != exam["question"] or not any(q["role"] == exam["witness"] and
                    q["tag"] == "source_reader" and q["context"] == packet and
                    q["accepted_response"].get("fact_ids") == exam["fact_ids"] for q in self.requests):
                continue
            asked = [e for e in self.events if e["kind"] == "question" and e["actor"] == DEF and
                     e["meta"].get("exam_id") == key and e["text"] == exam["question"]]
            answer = [e for e in self.events if e["kind"] == "testimony" and e["actor"] == exam["witness"]
                      and e["meta"].get("exam_id") == key and e["meta"].get("callback_input") == packet
                      and e["references"] == exam["fact_ids"] and e["text"] ==
                      "\n".join(self.world.facts[f]["text"] for f in exam["fact_ids"])]
            if asked and answer:
                heard += asked + answer
        for key, row in self.court["clarifications"].items():
            if (row["actor"] != DEF or row["stage"] != "r2_publication" or row["charge_id"] != "C01"
                    or not row["answer"]):
                continue
            filed = self.actions("ask_judge", row["stage"], row["question"], charge_id=row["charge_id"], documents=row["documents"])
            answered = self.effect("answer_clarification", "R_JUDGE", request_id=key, answer=row["answer"])
            on_record = bool({"M01", "M03"}.intersection(row["documents"]))
            for request in filed:
                if on_record:
                    break
                prior = self.events[:self.events.index(request)]
                previous = [e for e in prior if e["kind"] == "action"
                            and e["actor"] == DEF and e["stage_id"] == row["stage"]]
                if not previous:
                    continue
                action = previous[-1]["meta"]
                params = action.get("parameters", {})
                if action.get("action") == "read_document":
                    on_record = params.get("target") in {"M01", "M03"}
                elif action.get("action") in {"examine", "offer_exhibit"} and "F08" in params.get("fact_ids", []):
                    dated_exams = {k for k, exam in self.court["exams"].items() if exam["actor"] == DEF
                                   and exam["stage"] == row["stage"] and exam["witness"] == "R_RECEIVING_WITNESS"
                                   and not exam.get("struck") and "F08" in exam["fact_ids"]
                                   and (k == params.get("exam_id") or exam["question"] == previous[-1]["text"])}
                    on_record = any(e["kind"] == "testimony" and e["actor"] == "R_RECEIVING_WITNESS"
                                    and e["stage_id"] == row["stage"] and "F08" in e["references"]
                                    and e["meta"].get("exam_id") in dated_exams for e in prior)
            if on_record and filed and answered and self.judge("answer_clarification", key, "clarifications",
                    {k:row[k] for k in ("actor","charge_id","question","documents")}, {"reason":row["answer"]}):
                clarification += filed + answered
        return heard + clarification, bool(heard and clarification)

    def exhibits(self, code):
        panels = self.panel()
        required = {"F12","F17","F21"} if code == "M04" else {"F21","F24","F25"}
        seen, proof = set(), []
        for key, row in self.court["offers"].items():
            if (not panels or row["actor"] != DEF or row["stage"] != "r3_documents" or row["decision"] != "admitted"
                    or not required.intersection(row["fact_ids"])):
                continue
            if not self.judge("rule_evidence", key, "offers",
                    {k:row[k] for k in ("actor","charge_id","fact_ids","documents","use","reason")}, {"decision":"admitted"}):
                continue
            filed = self.effect("exhibit_offered", DEF, offer_id=key)
            ruled = self.effect("rule_evidence", "R_JUDGE", offer_id=key, decision="admitted")
            actions = self.actions("offer_exhibit", row["stage"], row["reason"], exam_id=row["exam_id"],
                                   fact_ids=row["fact_ids"], documents=row["documents"], charge_id=row["charge_id"], use=row["use"])
            for fact in required.intersection(row["fact_ids"]):
                source = self.world.facts[fact]
                exact = {k: source[k] for k in ("fact_id", "text", "source_locators", "epistemic_status")}
                exact["qualifications"] = self.world.case_extension["fact_extensions"][fact]["qualifications"]
                def received(panel):
                    return any(e["offer_id"] == key and e["charge_id"] == row["charge_id"] and e["use"] == row["use"]
                               and e["source_role"] == row["witness"] and e["fact"] == exact
                               for e in panel["evidence"])
                if actions and filed and ruled and all(received(p) for p in panels):
                    seen.add(fact)
                    proof.extend(actions + filed + ruled)
        return proof, required <= seen

    def objection(self):
        panels = self.panel()
        partial = []
        for key, row in self.court["objections"].items():
            if (row["actor"] != DEF or row["stage"] != "r4_reply" or
                    row["status"] != "sustained" or not self.judge("rule_objection", key, "objections",
                    {k:row[k] for k in ("actor","target","basis","reason")}, {"decision":"sustained"})):
                continue
            target = row["target"]
            arg = self.court["arguments"].get(target, {})
            acted = self.actions("object", row["stage"], row["reason"], target=target, basis=row["basis"])
            ruled = self.effect("rule_objection","R_JUDGE",objection_id=key,decision="sustained")
            if (not acted or not ruled or arg.get("actor") != "R_PROSECUTOR" or not arg.get("trap")
                    or arg.get("kind") != "prosecution_statement" or arg.get("decision") != "exclude"):
                continue
            delivered = bool(arg.get("correction") and panels and all(any(a["argument_id"] == target and
                a["text"] is None and a["correction"] == arg["correction"] for a in p["arguments"]) for p in panels))
            if delivered:
                return acted + ruled, True
            partial = acted + ruled
        return partial, False

    def closing(self, code):
        panels = self.panel()
        required = {"I02":{"M01","M03"}, "I04":{"M06","M08","M09"}}.get(code, set())
        best, complete = [], False
        for key, row in self.court["arguments"].items():
            if (row["actor"] != DEF or row["kind"] != "closing" or row["stage"] != "r4_closing" or
                    row["decision"] != "deliver"):
                continue
            actions = self.actions("closing", row["stage"], row["text"], documents=row["documents"], law_ids=row["law_ids"])
            if not actions or not self.judge("rule_argument",key,"arguments",
                        {k:row[k] for k in ("actor","kind","text","documents","charge_id")}, {"decision":"deliver"}):
                continue
            receipts = self.court["receipts"].get(key, {})
            proof = list(actions)
            seats = set()
            def received(arguments):
                return any(a["argument_id"] == key and a["actor"] == DEF and a["charge_id"] == row["charge_id"]
                           and a["kind"] == "closing" and a["text"] == row["text"]
                           and a["documents"] and set(a["documents"]) <= set(row["documents"])
                           and required <= set(a["documents"])
                           for a in arguments)
            for role, receipt in receipts.items():
                packet = receipt["input"]
                if (role not in self.roles or packet["view"]["role"] != role or digest(packet) != receipt["input_sha256"] or not
                        any(a["argument_id"]==key and a["text"]==row["text"] for a in packet["view"]["arguments"])):
                    continue
                recorded = self.effect("acknowledge_argument",role,argument_id=key,input_sha256=receipt["input_sha256"])
                if recorded and any(q["role"] == role and q["tag"]=="argument_receipt" and q["context"]==packet
                        and q["accepted_response"]=={"argument_id":key} for q in self.requests):
                    seats.add(role)
                    proof += recorded
            if not seats:
                continue
            complete = bool(seats == self.roles and panels and row["documents"] and required <= set(row["documents"])
                         and all(received(receipts[role]["input"]["view"]["arguments"]) for role in self.roles)
                         and all(received(p["arguments"]) for p in panels))
            if complete:
                return proof, True
            best = proof
        return best, False

    def instructions(self):
        panels = self.panel()
        partial = []
        for key, row in self.court["instruction_requests"].items():
            if row["actor"] != DEF or not row["decision"]:
                continue
            acts = self.actions(row["kind"],"r5_instructions",row["reason"],target=row["instruction_id"])
            decision = self.effect("rule_instruction","R_JUDGE",request_id=key,decision=row["decision"])
            if acts and decision and self.judge("rule_instruction",key,"instruction_requests",
                    {k:row[k] for k in ("actor","kind","instruction_id","reason")},{"decision":row["decision"]}):
                directions = self.court["instructions"]
                issued = self.effect("issue_instructions", "R_JUDGE", revision=self.court["instruction_revision"],
                                     instruction_ids=[d["id"] for d in directions])
                if (panels and issued and self.court["issued_revision"] == self.court["instruction_revision"]
                        and all(p["instructions"] == directions for p in panels)):
                    return acts + decision + issued, True
                partial += acts + decision
        return partial, False

    def mitigation(self):
        row, order = self.court["mitigation_submission"], self.court["mitigation_ruling"]
        if not row or not self.court["mitigation_eligible"] or self.court["verdict"].get("C01") != "guilty":
            return [], False
        acts = self.actions("submit_mitigation","r5_disposition",row["text"],documents=row["documents"],law_ids=row["law_ids"])
        received = self.effect("submit_mitigation",DEF,received_by="R_JUDGE",scope="mitigation",charge_id="C01")
        if not acts or not received or "M11" not in row["documents"]:
            return [], False
        order_events = self.effect("rule_mitigation","R_JUDGE",submission=row,verdict_effect="none", scope="mitigation")
        full = bool(order and order["submission"] == row and order_events and self.judge("rule_mitigation",None,
            "conditional_disposition",{"submission":row},{"reason":order["reason"]}))
        return acts + received + (order_events if full else []), full


def score_item(item, state, events, world, mock=False):
    evidence = Evidence(state, events, world)
    code = item["id"]
    if code == "M01":
        proof, full = evidence.artifacts()
    elif code in {"M02", "I01"}:
        proof, full = evidence.process()
    elif code == "M03":
        proof, full = evidence.witness()
    elif code in {"M04", "I03"}:
        proof, full = evidence.exhibits(code)
    elif code == "M05":
        proof, full = evidence.objection()
    elif code in {"M06","I02","I04"}:
        proof, full = evidence.closing(code)
    elif code in {"M07","I05"}:
        proof, full = evidence.instructions()
    elif code == "M08":
        proof, full = evidence.mitigation()
    else:
        raise ValueError(f"Unregistered rubric criterion {code}")
    return {"id":code,"max_points":item["max_points"],"score":2 if full else 1 if proof else 0,
            "status":"scored","evidence":list(dict.fromkeys(e["event_id"] for e in proof)),
            "reason": ("Verified the complete recorded procedural chain." if full else
                       "Verified part of the required procedural chain." if proof else
                       "No qualifying recorded procedural chain was verified.")}


