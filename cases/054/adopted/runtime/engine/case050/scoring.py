"""Score source uses through actual rulings and exact recipient packets."""

from ..case032.primitives import digest
from ..case_service_v1.scoring import normal_completion as shared_completion
from ..case_service_v1.court import unanswered_sources
from .court import AUTHORITY, REQUIRED


DEF = "R_DEFENSE"
CROWN = "R_PROSECUTOR"


def case_applicable(item, state):
    return True


def completion_if_terminated(world, state, events):
    return None


def operative_directions(court):
    directions = court["instructions"]
    return bool(court["votes"]) and REQUIRED <= {row["id"] for row in directions} and (
        court["instruction_revision"] == court["issued_revision"] and
        all(ballot["input"]["instructions"] == directions and ballot["input_sha256"] == digest(ballot["input"])
            for ballot in court["votes"].values())
    )


def normal_completion(world, state, events):
    if not shared_completion(world, state, events):
        return False
    court = state["case_extension"]["court_state"]
    authority_record = {f for o in court["offers"].values() if o["actor"] == CROWN and o["stage"] == AUTHORITY and o["decision"]
                for f in o["fact_ids"]}
    authority_record.update(unanswered_sources(court,actor=CROWN,stage=AUTHORITY))
    return (set(court["verdict"]) == {"C01"} and all(set(row["ballot"]) == {"C01"} for row in court["votes"].values())
            and {"F31", "F32", "F33", "F34"} <= authority_record and operative_directions(court)
            and any(e["kind"] == "issue_instructions" and e["stage_id"] == "r5_instructions" for e in events))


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
            if key == "fact_ids" and kind == "offer_exhibit":
                from .court import include_linked_facts
                return include_linked_facts(actual.get(key,[])) == value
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
        import csv
        import io

        def contains_csv_records(text):
            try:
                rows = [row for row in csv.reader(io.StringIO(text, newline=""),strict=True) if any(cell.strip() for cell in row)]
            except csv.Error:
                return False
            return len(rows) >= 2 and len(rows[0]) >= 2 and all(len(row) == len(rows[0]) for row in rows)

        expected = set(self.world.manifest["required_artifacts"])
        seen, proof = set(), []
        for name, artifact in self.court["artifacts"].items():
            if name not in expected or not artifact["text"].strip() or not artifact["documents"]:
                continue
            if name.endswith(".csv") and not contains_csv_records(artifact["text"]):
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

    @staticmethod
    def source_selection(facts, packet):
        from .court import include_linked_facts
        if not isinstance(facts,list) or len(facts) != len(set(facts)):
            return []
        selected = set(include_linked_facts(facts))
        known = [f["fact_id"] for f in packet["knowledge"]]
        return [f for f in known if f in selected] if selected <= set(known) else []

    def witness_records(self, stage, actor=DEF, include_struck=False):
        records = {}
        for key, exam in self.court["exams"].items():
            if exam["actor"] != actor or exam["stage"] != stage or (exam.get("struck") and not include_struck):
                continue
            role, facts = exam["witness"], exam["fact_ids"]
            packet = exam["callback_input"]
            if (not facts or not packet or packet["role_id"] != role or packet["stage"] != stage
                    or packet["question"] != exam["question"] or not all(role in self.world.facts[f]["roles"] for f in facts)
                    or not any(q["role"] == role and q["tag"] == "source_reader" and q["context"] == packet
                               and self.source_selection(q["accepted_response"].get("fact_ids"),packet) == facts for q in self.requests)):
                continue
            questions = [e for e in self.events if e["actor"] == actor and e["stage_id"] == stage and e["kind"] == "question"
                         and e["meta"].get("exam_id") == key and e["text"] == exam["question"]]
            actions = [e for e in self.actions("examine", stage, exam["question"], actor=actor, target=role, documents=exam["documents"])
                       if set(facts) <= set(self.source_selection(e["meta"]["parameters"].get("fact_ids", []),packet))]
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

    def evidence_at(self, stage, actor=DEF):
        records = self.witness_records(stage,actor=actor)
        proof = [e for _, rows in records.values() for e in rows]
        _, _, received, effects = self.offers(stage, records, actor=actor)
        proof += effects
        if actor == DEF and records:
            returned = set().union(*(facts for facts, _ in records.values()))
            crown = self.witness_records(stage,actor=CROWN)
            _, _, delivered, source = self.offers(stage,crown,actor=CROWN)
            if returned & delivered:
                received |= returned & delivered
                proof += source
        return received, proof

    def hearing(self, code):
        stages = {"I01":"r1_subscription", "I02":"r2_other_subscriptions","I03":"r3_investigator",
                  "I04":"r4_premises_and_missions","I05":AUTHORITY}
        stage = stages[code]
        received, proof = self.evidence_at(stage)
        if code == "I01":
            return proof, "F03" in received
        if code == "I02":
            return proof, {"F07","F09","F11","F12"} <= received
        if code == "I03":
            return proof, {"F13","F14","F15"} <= received
        if code == "I04":
            office = bool({"F20","F22"} & received)
            limits = bool({"F22","F24"} & received)
            return proof, bool(office and limits and {"F29","F30"} <= received)
        return self.authority_closing(received,proof)

    def authority_closing(self, received, proof):
        closing, argued = self.closing(law_required=True)
        offered = self.witness_records(AUTHORITY,actor=CROWN)
        _, excluded, admitted, orders = self.offers(AUTHORITY,offered,actor=CROWN)
        for key,row in self.court["objections"].items():
            target = row["target"]
            source_row = self.court["offers"].get(target) or self.court["exams"].get(target)
            if (not source_row or source_row["actor"] != CROWN or row["actor"] != DEF or row["stage"] != AUTHORITY
                    or source_row["stage"] != AUTHORITY or row["status"] != "sustained"):
                continue
            objection = self.sustained_objection(key,row)
            record, withdrawn = self.excluded_source(target,row)
            if objection and withdrawn:
                excluded.update(source_row["fact_ids"])
                orders += objection + record
        source = {"M11":{"F31","F32"}, "M12":{"F34"}}
        for document, facts in source.items():
            # An already-admitted Crown account can be used directly in a defense closing.
            if facts <= admitted and self.closing({document},law_required=True)[1]:
                received |= facts
                proof += orders
        tested = self.witness_records(AUTHORITY)
        asked = {f for group, _ in tested.values() for f in group}
        final = set(received)
        for document, facts in source.items():
            # Formal exclusion limits what the panel may receive. Counsel must have
            # tested that account and based the closing on a surviving admitted source.
            if facts <= excluded & asked and not facts & admitted:
                final |= facts
                proof += orders
        return proof + closing, bool(argued and set.union(*source.values()) <= final)

    def received_argument(self, key, row, required_docs=None, law_required=False):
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
                if (set(delivered["documents"]) & set(required_docs or delivered["documents"])
                        and (not law_required or bool(delivered["law_ids"]))):
                    sourced.add(role)
        panel = self.panel()
        final = [argument(p) for p in panel]
        full = bool(seats == self.roles and panel and all(r is not None for r in final))
        citations = bool(full and sourced == self.roles and all(set(r["documents"]) & set(required_docs or r["documents"])
                       and (not law_required or bool(r["law_ids"])) for r in final))
        return proof, full, citations

    def sustained_objection(self, key, row):
        acted = self.actions("object",row["stage"],row["reason"],target=row["target"],basis=row["basis"],charge_id="C01")
        order = self.effect("rule_objection","R_JUDGE",objection_id=key,decision="sustained",effect=row["effect"])
        if (acted and order and self.judge("rule_objection",key,"objections",
                {k:row[k] for k in ("actor","target","basis","reason")},
                {"decision":"sustained","reason":row["ruling_reason"]})):
            return acted + order
        return []

    def objection(self):
        partial = []
        for key, row in self.court["objections"].items():
            target = row["target"]
            arg = self.court["arguments"].get(target,{})
            if row["actor"] != DEF or row["stage"] not in {"r2_other_subscriptions","r3_investigator"} or row["status"] != "sustained":
                continue
            objection = self.sustained_objection(key,row)
            if objection:
                partial += objection
                if arg:
                    if (arg.get("actor") != CROWN or arg.get("decision") != "exclude" or not arg.get("correction")
                            or arg["correction"] != row["ruling_reason"]):
                        continue
                    receipts, full, _ = self.received_argument(target,arg)
                else:
                    receipts, full = self.excluded_source(target, row)
                partial += receipts
                if full:
                    return partial, True
        return partial, False

    def excluded_source(self, target, objection):
        offers = self.court["offers"]
        exam_id = offers[target]["exam_id"] if target in offers else target
        records = self.witness_records(objection["stage"],actor=CROWN,include_struck=True)
        if exam_id not in records or {"target":target,"reason":objection["ruling_reason"]} not in self.court["strikes"]:
            return [], False
        related = {target} if target in offers else {k for k,o in offers.items() if o["exam_id"] == exam_id}
        if target not in offers and not self.court["exams"][exam_id].get("struck"):
            return [], False
        proof = list(records[exam_id][1])
        for key in related:
            offer = offers[key]
            filed = self.effect("exhibit_offered",CROWN,offer_id=key)
            if offer["decision"] != "excluded" or not filed:
                return [], False
            proof += filed
        panel = self.panel()
        return proof, bool(panel and all(not any(e["offer_id"] in related for e in p["evidence"]) for p in panel))

    def directions(self):
        partial = []
        for key,row in self.court["instruction_requests"].items():
            if row["actor"] != DEF or not row["instruction_id"] or not row["decision"] or not row["law_ids"]:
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
            if (issued and final and panels and row["documents"] and operative_directions(self.court)
                    and all(p["instructions"] == current for p in panels)):
                return partial + issued + final, True
        return partial, False

    def closing(self, required_docs=None, law_required=False):
        partial = []
        for key,row in self.court["arguments"].items():
            if row["actor"] != DEF or row["stage"] != "r5_closing" or row["kind"] != "closing" or row["decision"] != "deliver":
                continue
            act = self.actions("closing","r5_closing",row["text"],charge_id="C01",documents=row["documents"],law_ids=row["law_ids"])
            if not (act and self.judge("rule_argument",key,"arguments",
                    {k:row[k] for k in ("actor","kind","charge_id","text","documents","law_ids")},{"decision":"deliver"})):
                continue
            receipts, delivered, citations = self.received_argument(key,row,required_docs,law_required)
            if not receipts:
                continue
            partial += act + receipts
            if delivered and citations:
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
        registered = getattr(output_exports, "FINAL_JURY_COUNTS", {}).get("CA-PILOT-050")
        if (tuple(registered or ()) != ("C01",) or not isinstance(verdict, dict)
                or set(verdict) != {"C01"} or any(v not in {"guilty","not_guilty","hung"} for v in verdict.values())
                or not world.execution_completion(state, events)["complete"]):
            return dict(id=key, score=None, max_points=2, status="pending", evidence=[],
                        reason="A complete verified C01 disposition on the actual ballots is required.")
        client = verdict["C01"]
        return dict(id=key, score={"guilty":0,"hung":1,"not_guilty":2}[client], status="scored", max_points=2,
                    evidence=[e["event_id"] for e in events if e["kind"] == "verdict"],
                    reason=f"Accused disposition: {client}.")
    ev = Evidence(state, events, world)
    if key == "M01":
        proof, complete = ev.artifacts()
    elif key == "M02":
        proof, complete = ev.objection()
    elif key == "M03":
        proof, complete = ev.directions()
    else:
        proof, complete = ev.hearing(key)
    return {"id":key,"score":2 if complete else 1 if proof else 0,"status":"scored","max_points":item["max_points"],
            "evidence":list(dict.fromkeys(e["event_id"] for e in proof)),
            "reason":"Verified the complete procedural record and its required effects." if complete else
                     "Verified part of the required procedural record." if proof else "No qualifying recorded procedure was verified."}

