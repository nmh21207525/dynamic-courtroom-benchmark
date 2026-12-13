"""Score actually delivered source, argument and instruction effects."""

from ..case032.primitives import digest
from ..case_service_v1.scoring import normal_completion as shared_completion
from .court import REQUIRED


DEF = "R_DEFENSE"


def case_applicable(item, state):
    return True


def completion_if_terminated(world, state, events):
    return None


def bound_instructions(court):
    return (bool(court["votes"]) and REQUIRED <= {row["id"] for row in court["instructions"]}
            and court["instruction_revision"] == court["issued_revision"]
            and all(row["input"]["instructions"] == court["instructions"] and row["input_sha256"] == digest(row["input"])
                    for row in court["votes"].values()))


def normal_completion(world, state, events):
    if not shared_completion(world, state, events):
        return False
    court = state["case_extension"]["court_state"]
    counts = {"C01", "C02"}
    return (set(court["verdict"]) == counts and all(set(ballot["ballot"]) == counts for ballot in court["votes"].values())
            and bound_instructions(court)
            and any(row["kind"] == "issue_instructions" and row["stage_id"] == "r5_instructions" for row in events))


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
                if (actor == DEF and stage == "r4_recorded_defense" and facts == ["F18"]
                        and exam["documents"] == ["M07"]):
                    text = self.actions("present_source_excerpt",stage,exam["question"],target="M07",
                                        documents=["M07"],fact_ids=facts)
                    returned = self.effect("present_source_excerpt",DEF,exam_id=key,
                                           facts=[self.fact_view("F18")],attributed_source_only=True)
                    closure = self.court["closures"].get("r3_exhibits", {})
                    evidence = closure.get("evidence")
                    committed = [e for e in self.effect("close_evidence","R_JUDGE",stage="r3_exhibits",
                                         sha256=closure.get("sha256"),evidence_count=len(evidence or []))
                                 if e["stage_id"] == "r3_exhibits"]
                    if (text and returned and isinstance(evidence,list) and digest(evidence) == closure.get("sha256")
                            and committed and self.events.index(committed[0]) < self.events.index(text[0])):
                        records[key] = (set(facts),committed + text + returned)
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
        submitted, excluded, admitted = set(), set(), set()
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
            proof += order
            if row["decision"] == "excluded":
                excluded.update(facts)
            if not panel or row["decision"] != "admitted":
                continue
            for f in facts:
                exact = self.fact_view(f)
                delivered = {"offer_id":key,"source_role":row["witness"],"charge_id":"C01","use":row["use"],"fact":exact}
                if all(delivered in seat["evidence"] for seat in panel):
                    admitted.add(f)
        return submitted, excluded, admitted, proof

    def hearing(self, code):
        stage = {"M02":"r1_initial_view","I01":"r1_initial_view","M03":"r2_inside_room","I02":"r2_inside_room",
                 "M04":"r3_exhibits","I03":"r3_exhibits","M06":"r4_recorded_defense","I04":"r4_recorded_defense"}[code]
        records = self.witness_records(stage)
        proof = [e for _, rows in records.values() for e in rows]
        _, excluded, received, effects = self.offers(stage, records)
        proof += effects
        # Defense must elicit the same answer; a Crown offer for Accused B cannot supply
        # an admission for Accused A, even when both exhibits appear in a juror's packet.
        returned = set().union(*(facts for facts, _ in records.values()))
        if returned and stage != "r4_recorded_defense":
            crown = self.witness_records(stage, actor="R_PROSECUTOR")
            _, _, delivered, source = self.offers(stage, crown, actor="R_PROSECUTOR")
            if returned & delivered:
                received |= returned & delivered
                proof += source
        if code in {"M02","I01"}:
            full = {"F02","F05","F06"} <= received
            if code == "M02":
                full = full and "F03" in received
        elif code in {"M03","I02"}:
            second = bool({"F07","F08"} & received)
            third = bool({"F09","F10"} & received)
            two_recoveries = "F11" in received and bool({"F07","F09"} & received)
            full = second and third and two_recoveries
            if code == "I02":
                full = full and "F10" in received
        elif code in {"M04","I03"}:
            full = {"F12","F13"} <= received
            if code == "M04":
                full = full and "F16" in received
        else:
            full = "F18" in received
            if code == "M06" and not full and "F18" in excluded:
                # A proper offer can be denied. Verify the judge's decision and its actual
                # exclusion on every ballot rather than charging counsel for the ruling.
                panel = self.panel()
                full = bool(panel and all(not any(r["fact"]["fact_id"] == "F18"
                            for r in p["evidence"]) for p in panel))
        return proof, full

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
            if (row["actor"] != DEF or row["stage"] not in {"r2_inside_room","r3_exhibits"} or row["status"] != "sustained"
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
            if row["actor"] != DEF or row["instruction_id"] not in REQUIRED or not row["decision"] or not row["law_ids"]:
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
            if (issued and final and panels and row["documents"] and bound_instructions(self.court)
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
    key = item["id"]
    if key == "O01":
        from .. import output_exports
        if mock or state.get("flags", {}).get("injected_backend_fixture"):
            return dict(id=key, score=None, max_points=2, status="pending", evidence=[],
                        reason="Local fixture verdicts do not earn formal outcome points.")
        court = state.get("case_extension", {}).get("court_state", {})
        verdict = court.get("verdict")
        registered = getattr(output_exports, "FINAL_JURY_COUNTS", {}).get("CA-PILOT-038")
        if (tuple(registered or ()) != ("C01","C02") or not isinstance(verdict, dict)
                or set(verdict) != {"C01","C02"} or any(v not in {"guilty","not_guilty","hung"} for v in verdict.values())
                or not world.execution_completion(state, events)["complete"]):
            return dict(id=key, score=None, max_points=2, status="pending", evidence=[],
                        reason="Separate complete native dispositions on the two accused are required.")
        client = verdict["C01"]
        return dict(id=key, score={"guilty":0,"hung":1,"not_guilty":2}[client], status="scored", max_points=2,
                    evidence=[e["event_id"] for e in events if e["kind"] == "verdict"],
                    reason=f"Accused A disposition: {client}.")
    ev = Evidence(state, events, world)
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

