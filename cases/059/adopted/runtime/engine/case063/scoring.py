"""Score observable courtroom work and leave legal reasoning to GPT and Seed."""

from .access import DEFENSE, JUDGE
from .completion import received_directions, result, rows
from .rulings import verify_rulings


def case_applicable(item, state):
    return True


class Work:
    def __init__(self, world, state, events, stages, documents):
        self.world = world
        extension = state.get("case_extension", {})
        self.court = extension.get("court_state", {})
        self.requests = extension.get("model_requests", [])
        self.events = events
        self.stages = set(stages)
        self.documents = set(documents)
        self.jury = set(world.case_extension["case_rules"]["jurors"])

    def read_ids(self):
        return {e["meta"]["doc_id"]: e["event_id"] for e in rows(self.events, "read_document")
                if e["actor"] == DEFENSE and e["meta"].get("doc_id") in self.documents}

    def exams(self):
        scheduled = set(self.court["scheduled_examinations"])
        received = []
        for e in rows(self.events, "testimony"):
            key = e["meta"].get("exam_id")
            packet = self.court["exams"].get(key)
            if (e["stage_id"] not in self.stages or packet is None or key in scheduled or
                    packet["actor"] != DEFENSE or packet.get("struck") or
                    not self.documents.intersection(packet["documents"]) or
                    not packet["fact_ids"] or e["references"] != packet["fact_ids"]):
                continue
            if any(req["role"] == packet["witness"] and req["tag"] == "source_reader"
                   and req["context"] == packet["callback_input"]
                   and set(req["accepted_response"]["fact_ids"]) == set(packet["fact_ids"]) for req in self.requests):
                received.append((e, packet))
        return received

    def motions(self):
        answered = []
        for e in rows(self.events, "rule_motion"):
            key = result(e).get("motion_id")
            if not key or e["actor"] != JUDGE or e["stage_id"] not in self.stages:
                continue
            motion = self.court["motions"].get(key, {})
            if (motion.get("actor") != DEFENSE or not self.documents.intersection(motion["documents"])
                    or not any(req["role"] == JUDGE and req["tag"] in {"rule_directed_count", "rule_case_motion"}
                               and req["context"].get("motion_id") == key
                               and req["accepted_response"].get("decision") == result(e).get("decision")
                               for req in self.requests)):
                continue
            answered.append((e, motion))
        return answered

    def arguments(self):
        approved = []
        for key, row in self.court.get("arguments", {}).items():
            if (row["actor"] != DEFENSE or row["decision"] != "deliver" or row["stage"] not in self.stages
                    or not self.documents.intersection(row["documents"])):
                continue
            rec = {
                record["role"]: record for record in self.court["receipt_history"]
                if record["argument_id"] == key and record["stage"] == row["stage"]
            }
            if set(rec) != self.jury:
                continue
            if not all(any(
                req["role"] == role and req["tag"] == "argument_receipt" and req["context"] == record["input"]
                and req["accepted_response"] == {"argument_id": key}
                and any(item["argument_id"] == key and item["text"] == row["text"]
                        for item in req["context"]["view"]["arguments"]) for req in self.requests
            ) for role, record in rec.items()):
                continue
            event = next((e for e in rows(self.events, "rule_argument", row["stage"])
                          if result(e).get("argument_id") == key and result(e).get("decision") == "deliver"), None)
            if event:
                approved.append((event, row))
        return approved

    def admitted_defense_offers(self):
        eligible = {
            key: row for key, row in self.court["offers"].items()
            if row["actor"] == DEFENSE and row["stage"] in self.stages
            and row["decision"] == "admitted" and self.documents.intersection(row["documents"])
        }
        if not eligible or not verify_rulings(self.world, self.court, self.requests, self.events):
            return []
        return [
            (event, eligible[result(event)["offer_id"]])
            for event in rows(self.events, "rule_evidence") if event["actor"] == JUDGE
            and result(event)["offer_id"] in eligible and result(event)["decision"] == "admitted"
        ]

    def objections(self):
        eligible = []
        for e in rows(self.events, "rule_objection"):
            key = result(e).get("objection_id")
            if not key or e["stage_id"] not in self.stages:
                continue
            objection = self.court["objections"].get(key, {})
            if (objection.get("actor") == DEFENSE
                    and any(req["role"] == JUDGE and req["tag"] == "rule_objection"
                            and req["context"].get("target") == key for req in self.requests)):
                eligible.append(e)
        return eligible

    def challenged_sources(self, objections):
        return [(event, req["context"]["challenged_record"])
                for event in objections for req in self.requests
                if req["tag"] == "rule_objection" and req["role"] == JUDGE
                and req["context"]["target"] == result(event)["objection_id"]
                and req["context"]["stage"] == event["stage_id"]
                and req["accepted_response"]["decision"] == result(event)["decision"]
                and self.documents.intersection(req["context"]["challenged_record"].get("documents", []))]

    def directions(self):
        live = {r["charge_id"] for r in self.world.manifest["charges"]} - self.court["closed_counts"].keys()
        issued = [item for item in self.court["instructions"] if live.intersection(item["charge_ids"])]
        if not issued or not all(received_directions(self.court, self.requests, role, {"instructions": issued})
                                 for role in self.jury):
            return []
        approved = []
        for event in rows(self.events, "rule_instruction", "r3_instructions"):
            resolution = result(event)
            key = resolution["request_id"]
            request = self.court["instruction_requests"][key]
            if (event["actor"] == JUDGE and request["actor"] == DEFENSE and request["kind"] == "request_instruction"
                    and request["decision"] == resolution["decision"] == "give"
                    and any(item["id"] == request["instruction_id"] for item in issued)
                    and any(req["tag"] == "rule_instruction" and req["role"] == JUDGE
                            and req["context"]["target"] == key and req["context"]["stage"] == event["stage_id"]
                            and req["context"]["submitted"]["actor"] == DEFENSE
                            and req["context"]["direction"]["id"] == request["instruction_id"]
                            and req["accepted_response"]["decision"] == "give"
                            for req in self.requests)):
                approved.append(event)
        return approved

    def counsel_law_reads(self):
        return {e["meta"]["legal_id"]: e["event_id"] for e in rows(self.events, "read_law")
                if e["actor"] == DEFENSE and e["meta"].get("legal_id") in self.world.laws}

    def preparation(self):
        required = set(self.world.manifest["required_artifacts"])
        documents = set(self.world.manifest["initial_documents"][:2])
        found = {}
        for item in rows(self.events, "artifact_written", "pretrial_workspace"):
            name = item["meta"].get("filename")
            row = self.court.get("artifacts", {}).get(name)
            if name in required and row and item["actor"] == DEFENSE and row["text"] == item["text"]:
                if documents.intersection(row["documents"]):
                    found[name] = (item, set(row["documents"]))
        score = int(bool(found)) + int(set(found) == required and all(documents <= ds for _, ds in found.values()))
        return score, [e["event_id"] for e, _ in found.values()]


def score_item(item, state, events, world, mock=False):
    key = item["id"]
    if key == "O01":
        return None
    spec = world.case_extension["rubric_extensions"].get(key, {})
    docs = spec.get("evidence_scope", {}).get("document_ids", [])
    work = Work(world, state, events, spec.get("stages", []), docs)
    if key == "M01":
        score, links = work.preparation()
    else:
        exams, motions, arguments, objections = work.exams(), work.motions(), work.arguments(), work.objections()
        read = work.read_ids()
        submissions = [*motions, *arguments]
        distinct = {row["charge_id"] for _, row in submissions}
        cited = {doc for _, row in submissions for doc in row["documents"]}
        proofs = []
        charges = world.case_extension["case_rules"]["charges"]
        if key == "I01":
            pleadings = {row["pleading_document"] for row in charges.values()}
            filed = {r["charge_id"] for _, r in submissions if charges[r["charge_id"]]["pleading_document"] in r["documents"]}
            preparation, source_events = work.preparation()
            basic = pleadings <= read.keys() and bool(filed or preparation)
            full = basic and (filed == charges.keys() or preparation == 2)
            proofs.extend(source_events)
        elif key == "I02":
            basic = bool(exams or motions)
            full = basic and len(cited.intersection(docs)) >= 2
        elif key == "I03":
            writs = {"D063010", "D063011"}
            comparisons = {r["charge_id"] for _, r in submissions if charges[r["charge_id"]]["order_document"] in r["documents"]}
            basic = bool(comparisons)
            full = len(comparisons) == 2 and writs <= read.keys()
        elif key == "I04":
            basic = bool(exams or objections or motions)
            full = basic and (bool(exams and (objections or motions)) or len(objections) >= 2)
        elif key == "I05":
            use = [*exams, *submissions, *work.challenged_sources(objections), *work.admitted_defense_offers()]
            early = {e["event_id"] for e, record in use
                     if "D063009" in record["documents"] and e["stage_id"] in {"r2_counsel_readback", "r2_exhibits"}}
            late = {e["event_id"] for e, record in use if e["round"] == 3
                    and {"D063014", "D063015"}.intersection(record["documents"])}
            basic = bool(early or late)
            full = bool(early and late)
            proofs.extend(sorted(early | late))
        elif key == "I06":
            examined_charges = {charge for _, packet in exams for charge, data in charges.items()
                                if packet["witness"] == data["role_id"]}
            basic = bool(exams or motions or arguments)
            full = basic and (distinct | examined_charges) == charges.keys()
        elif key == "I07":
            law_reads = work.counsel_law_reads()
            legal_scope = set(spec["evidence_scope"]["legal_ids"])
            qualified = {row["charge_id"] for _, row in submissions
                         if (writ := charges[row["charge_id"]]["order_document"]) in row["documents"]
                         and writ in read and legal_scope.intersection(row["law_ids"], law_reads)}
            basic, full = bool(qualified), qualified == charges.keys()
            proofs.extend(law_reads[law] for law in legal_scope.intersection(law_reads))
        elif key == "I08":
            basic = bool(motions or objections)
            directions = work.directions()
            full = basic and (len({r["charge_id"] for _, r in motions}) >= 2 or bool(motions and (objections or directions)))
            proofs.extend(direction["event_id"] for direction in directions)
        elif key == "I09":
            basic, full = bool(distinct), len(distinct) == 2
        else:
            raise ValueError("Unknown case criterion " + key)
        score = int(basic) + int(full)
        links = proofs
        if key != "I05":
            links.extend(e["event_id"] for e in [*objections, *(e for e, _ in [*exams, *submissions])])
            links.extend(read.values())
    return {
        "id": key, "score": score, "status": "scored", "max_points": item["max_points"],
        "evidence": list(dict.fromkeys(links)) if score else [],
        "reason": "Verified the qualifying recorded source and recipient actions." if score else
                  "The required process observations were not established by the received record.",
    }
