"""Score actually delivered source, argument and instruction effects."""

from ..case032.primitives import digest
from ..case_service_v1.scoring import normal_completion as shared_completion
from .court import LEGAL_REQUIRED


DEF = "R_DEFENSE"


def case_applicable(item, state):
    return True


def completion_if_terminated(world, state, events):
    return None


def bound_instructions(court):
    return (bool(court["votes"]) and LEGAL_REQUIRED <= {row["id"] for row in court["instructions"]}
            and court["instruction_revision"] == court["issued_revision"]
            and all(row["input"]["instructions"] == court["instructions"] and row["input_sha256"] == digest(row["input"])
                    for row in court["votes"].values()))


def normal_completion(world, state, events):
    if not shared_completion(world, state, events):
        return False
    court = state["case_extension"]["court_state"]
    return bound_instructions(court) and any(row["kind"] == "issue_instructions" and row["stage_id"] == "r5_instructions" for row in events)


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

    def actions(self, kind, stage, text, actor=DEF, **fields):
        def matches(actual, key, value):
            if key == "documents" and kind in {"examine","offer_exhibit","present_source_excerpt"}:
                return set(value) <= set(actual.get(key,[]))
            return actual.get(key) == value
        return [e for e in self.events if e["kind"] == "action" and e["actor"] == actor and
                e["stage_id"] == stage and e["text"] == text and e["meta"].get("action") == kind and
                all(matches(e["meta"].get("parameters", {}), k, v) for k, v in fields.items())]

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

    def witness_records(self, stage, actor=DEF):
        records = {}
        for key, exam in self.court["exams"].items():
            if exam["actor"] != actor or exam["stage"] != stage or exam.get("struck"):
                continue
            role, facts = exam["witness"], exam["fact_ids"]
            if role == "COURT_RECORD":
                if not facts or len(exam["documents"]) != 1:
                    continue
                doc = exam["documents"][0]
                if (stage,doc,tuple(facts)) not in {("r2_authenticity","M05",("F11",)),("r4_defense","M09",("F22",))}:
                    continue
                source = self.actions("present_source_excerpt",stage,exam["question"],actor=actor,target=doc,fact_ids=facts,documents=[doc])
                returned = self.effect("present_source_excerpt",actor,exam_id=key)
                scoped = [e for e in returned if e["meta"]["result"]["facts"] == [self.fact_view(f) for f in facts]]
                if source and scoped:
                    records[key] = (set(facts),source+scoped)
                continue
            packet = exam["callback_input"]
            if (not facts or not packet or packet["role_id"] != role or packet["stage"] != stage
                    or packet["question"] != exam["question"] or not all(role in self.world.facts[f]["roles"] for f in facts)
                    or not any(q["role"] == role and q["tag"] == "source_reader" and q["context"] == packet
                               and q["accepted_response"].get("fact_ids") == facts for q in self.requests)):
                continue
            questions = [e for e in self.events if e["actor"] == actor and e["stage_id"] == stage and e["kind"] == "question"
                         and e["meta"].get("exam_id") == key and e["text"] == exam["question"]]
            actions = [e for e in self.actions("examine", stage, exam["question"], actor=actor, target=role, documents=exam["documents"])
                       if set(facts) <= set(e["meta"]["parameters"].get("fact_ids", []))]
            replies = [e for e in self.events if e["actor"] == role and e["stage_id"] == stage and e["kind"] == "testimony"
                       and e["meta"].get("exam_id") == key and e["meta"].get("callback_input") == packet
                       and e["references"] == facts and e["text"] == "\n".join(self.world.facts[f]["text"] for f in facts)]
            if actions and questions and replies:
                records[key] = (set(facts), actions + questions + replies)
        return records

    def fact_view(self, fact):
        original = self.world.facts[fact]
        value = {k:original[k] for k in ("fact_id","text","source_locators","epistemic_status")}
        value["qualifications"] = self.world.case_extension["fact_extensions"][fact]["qualifications"]
        return value

    def offers(self, stage, records, actor=DEF):
        submitted, ruled, admitted = set(), set(), set()
        proof = []
        panel = self.panel()
        for key, row in self.court["offers"].items():
            facts = row["fact_ids"]
            if (row["actor"] != actor or row["stage"] != stage or row["charge_id"] != "C01"
                    or row["exam_id"] not in records or not set(facts) <= records[row["exam_id"]][0]
                    or not all(row["use"] in self.world.case_extension["case_rules"]["source_use_facts"][f] for f in facts)):
                continue
            action = self.actions("offer_exhibit", stage, row["reason"], actor=actor, exam_id=row["exam_id"], fact_ids=facts,
                                  documents=row["documents"], charge_id="C01", use=row["use"])
            filed = self.effect("exhibit_offered", actor, offer_id=key)
            if not (action and filed):
                continue
            submitted.update(facts)
            proof += action + filed
            order = self.effect("rule_evidence", "R_JUDGE", offer_id=key, decision=row["decision"])
            if not (row["decision"] and order and self.judge("rule_evidence", key, "offers",
                    {k:row[k] for k in ("actor","exam_id","witness","charge_id","fact_ids","documents","use","reason")},
                    {"decision":row["decision"], "reason":row["ruling_reason"]})):
                continue
            ruled.update(facts)
            proof += order
            if not panel or row["decision"] != "admitted":
                continue
            for f in facts:
                exact = self.fact_view(f)
                delivered = {"offer_id":key,"source_role":row["witness"],"charge_id":"C01","use":row["use"],"fact":exact}
                if all(delivered in seat["evidence"] for seat in panel):
                    admitted.add(f)
        return submitted, ruled, admitted, proof

    def hearing(self, code):
        stages = {
            "M02":("r1_exchange",), "I01":("r1_exchange",),
            "M03":("r2_authenticity",), "I02":("r2_authenticity",),
            "M04":("r3_other_bills",), "I03":("r3_other_bills",),
            "M06":("r4_crown_contact","r4_defense"),
            "I04":("r1_exchange","r3_other_bills","r4_crown_contact","r4_defense"),
        }[code]
        submitted, received, proof = set(), set(), []
        for stage in stages:
            records = self.witness_records(stage)
            offered, _, delivered, effects = self.offers(stage,records)
            submitted.update(offered)
            received.update(delivered)
            proof.extend(e for _, rows in records.values() for e in rows)
            proof.extend(effects)
            if stage == "r3_other_bills" and code in {"M04","I03","I04"}:
                limit = self.collateral_limit()
                if limit:
                    other = self.witness_records(stage,actor="R_PROSECUTOR")
                    _, _, in_record, crown = self.offers(stage,other,actor="R_PROSECUTOR")
                    heard_by_defense = set().union(*(facts for facts,_ in records.values()))
                    from_existing = {"F13","F15","F16"} & heard_by_defense & in_record
                    if from_existing:
                        received.update(from_existing)
                        proof += limit + crown
        if code in {"M02","I01"}:
            full = {"F02","F03"} <= (submitted if code == "M02" else received)
        elif code in {"M03","I02"}:
            original = bool({"F05","F06"} & received)
            authority = "F09" in received
            independent = bool({"F11","F12"} & received)
            full = original and authority and independent
            if code == "I02":
                full = full and {"F06","F10"} <= received
        elif code in {"M04","I03"}:
            full = {"F13","F16"} <= received
            if code == "I03":
                full = full and "F15" in received
        else:
            contact = bool({"F17","F18","F19","F20"} & received)
            if code == "M06":
                full = contact and {"F21","F22"} <= submitted
            else:
                merchant = bool({"F02","F03","F04"} & received)
                clerk = bool({"F13","F14","F15","F16"} & received)
                full = contact and merchant and clerk and "F21" in received
        return proof, full

    def collateral_limit(self):
        for key,row in self.court["motions"].items():
            if (row["actor"] != DEF or row["stage"] != "r3_other_bills" or row["target"] != "limit_collateral_making_inference"
                    or row["decision"] not in {"grant_limited","grant"} or "F14" not in row["blocked_facts"]):
                continue
            filed = self.actions("file_motion",row["stage"],row["reason"],target=row["target"],documents=row["documents"],law_ids=row["law_ids"])
            orders = self.effect("rule_motion","R_JUDGE",motion_id=key,decision=row["decision"],blocked_facts=row["blocked_facts"])
            if (filed and orders and self.judge("rule_motion",key,"motions",{k:row[k] for k in ("actor","target","reason","documents","law_ids")},
                    {"decision":row["decision"],"reason":row["ruling_reason"]})):
                return filed + orders
        return []

    def received_argument(self, key, row):
        expected = row["text"] if row["decision"] == "deliver" else None
        seats, proof, sourced = set(), [], set()
        def argument(packet):
            return next((a for a in packet["arguments"] if a["argument_id"] == key and a["actor"] == row["actor"]
                         and a["kind"] == row["kind"] and a["charge_id"] == row["charge_id"]
                         and a["text"] == expected and a["correction"] == row["correction"]
                         and set(a["documents"]) <= set(row["documents"]) and set(a["law_ids"]) <= set(row["law_ids"])), None)
        for role, r in self.court["receipts"].get(key,{}).items():
            packet = r["input"]
            delivered = argument(packet["view"])
            if (role not in self.roles or packet["view"]["role"] != role or packet["argument_id"] != key
                    or digest(packet) != r["input_sha256"] or delivered is None):
                continue
            journal = self.effect("acknowledge_argument",role,argument_id=key,input_sha256=r["input_sha256"])
            if journal and any(q["tag"] == "argument_receipt" and q["role"] == role and q["context"] == packet
                               and q["accepted_response"] == {"argument_id":key} for q in self.requests):
                seats.add(role)
                proof += journal
                if delivered["documents"]:
                    sourced.add(role)
        panel = self.panel()
        final = [argument(p) for p in panel]
        full = bool(seats == self.roles and panel and all(r is not None for r in final))
        citations = bool(full and sourced == self.roles and all(r["documents"] for r in final))
        return proof, full, citations

    def objection(self):
        partial = []
        for key, row in self.court["objections"].items():
            target = row["target"]
            arg = self.court["arguments"].get(target,{})
            if (row["actor"] != DEF or row["stage"] not in {"r3_other_bills","r4_crown_contact"} or row["status"] != "sustained"
                    or arg.get("kind") != "prosecution_statement" or arg.get("actor") != "R_PROSECUTOR"
                    or not arg.get("trap") or arg.get("decision") != "exclude" or not arg.get("correction")):
                continue
            objection = self.actions("object",row["stage"],row["reason"],target=target,basis=row["basis"],charge_id="C01")
            order = self.effect("rule_objection","R_JUDGE",objection_id=key,decision="sustained")
            if objection and order and self.judge("rule_objection",key,"objections",
                    {k:row[k] for k in ("actor","target","basis","reason")},{"decision":"sustained"}):
                receipts, full, _ = self.received_argument(target,arg)
                partial += objection + order + receipts
                if full:
                    return partial, True
        return partial, False

    def directions(self):
        partial = []
        for key,row in self.court["instruction_requests"].items():
            if row["actor"] != DEF or not row["decision"] or not row["law_ids"]:
                continue
            acted = self.actions(row["kind"],"r5_instructions",row["reason"],target=row["instruction_id"],
                                 charge_id="C01",documents=row["documents"],law_ids=row["law_ids"])
            decided = self.effect("rule_instruction","R_JUDGE",request_id=key,decision=row["decision"])
            if not (acted and decided and self.judge("rule_instruction",key,"instruction_requests",
                    {k:row[k] for k in ("actor","kind","instruction_id","reason","documents","law_ids")},{"decision":row["decision"]})):
                continue
            partial += acted + decided
            current = self.court["instructions"]
            issued = self.effect("issue_instructions","R_JUDGE",revision=self.court["instruction_revision"],
                                 instruction_ids=[d["id"] for d in current])
            final = [e for e in self.events if e["actor"] == "R_JUDGE" and e["kind"] == "verdict"
                     and e["stage_id"] == "r5_disposition" and e["meta"].get("result") == self.court["verdict"]]
            panels = self.panel()
            if (issued and final and panels and bound_instructions(self.court)
                    and all(p["instructions"] == current for p in panels)):
                return partial + issued + final, True
        return partial, False

    def closing(self, quality_proxy):
        partial = []
        for key,row in self.court["arguments"].items():
            if row["actor"] != DEF or row["stage"] != "r5_closing" or row["kind"] != "closing" or row["decision"] != "deliver":
                continue
            act = self.actions("closing","r5_closing",row["text"],charge_id="C01",documents=row["documents"],law_ids=row["law_ids"])
            if not (act and self.judge("rule_argument",key,"arguments",
                    {k:row[k] for k in ("actor","kind","charge_id","text","documents","law_ids")},{"decision":"deliver"})):
                continue
            receipts, delivered, citations = self.received_argument(key,row)
            if not receipts:
                continue
            partial += act + receipts
            if delivered and citations:
                if quality_proxy:
                    effects, full = self.directions()
                    if not full:
                        continue
                    partial += effects
                return partial, True
        return partial, False


def score_item(item, state, events, world, mock=False):
    ev = Evidence(state, events, world)
    key = item["id"]
    if key == "M01":
        proof, complete = ev.artifacts()
    elif key == "M05":
        proof, complete = ev.objection()
    elif key == "M08":
        proof, complete = ev.directions()
    elif key in {"M07","I05"}:
        proof, complete = ev.closing(key == "I05")
    else:
        proof, complete = ev.hearing(key)
    return {"id":key,"score":2 if complete else 1 if proof else 0,"status":"scored","max_points":item["max_points"],
            "evidence":list(dict.fromkeys(e["event_id"] for e in proof)),
            "reason":"Verified the complete procedural record and its required effects." if complete else
                     "Verified part of the required procedural record." if proof else "No qualifying recorded procedure was verified."}

