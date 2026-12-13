"""Apply the predeclared operation checks and retain the two quality interfaces."""

from collections import defaultdict

from ..case032.primitives import digest
from ..case_service_v1.court import DEF
from .court import CHARGE, CLOSURE_STAGE, EXCHANGE


ROUND_ONE = "r1_inquiry"
ROUND_TWO = "r2_inquiry"
EVIDENCE_DOCS = {"D059002", "D059003", "D059004", "D059005", "D059006", "D059007", "D059008"}
CLOSING_LAWS = {"L059_WAREHOUSE", "L059_PRINCIPAL", "L059_INFERENCE", "L059_TAKING", "L059_ORAL_CONTEXT"}
EXAMINATION = {
    "I02": (ROUND_ONE, ("TOLL_DIRECT", "TOLL_REEXAM"), ("TOLL_CROSS",)),
    "I04": (ROUND_TWO, ("OWNER_RECOVERY",), ("OWNER_RECOVERY_CROSS",)),
    "I05": (ROUND_TWO, ("OWNER_ARRIVAL", "OWNER_RECOVERY"), ("OFFICER_INITIAL_SEARCH", "OFFICER_CROSS")),
    "I07": (ROUND_TWO, ("PUBLIC_HOUSE_SIGHTING",), ("PUBLIC_HOUSE_CROSS",)),
}
ADJUDICATED_ID = {"rule_argument": "argument_id", "rule_evidence": "offer_id", "rule_motion": "motion_id",
                  "rule_objection": "objection_id", "rule_instruction": "request_id"}
ORAL_DIRECTION = "J059_ORAL_SCOPE"
INDEPENDENT_ESTIMATES = ("OWNER_CIRCUIT", "TOLL_DIRECT")


class ProcessRecord:
    def __init__(self, world, state, events):
        ext = state["case_extension"]
        self.world = world
        self.court = ext["court_state"]
        self.requests = ext["model_requests"]
        self.events = events
        self.exam_links = {}
        prior = None
        for event in self.court["events"]:
            if event["kind"] == "accepted_action":
                prior = event
            elif event["kind"] == "examine" and prior is not None:
                self.exam_links[event["data"]["exam_id"]] = prior

    def ruling(self, action, target, decisions=None):
        result_key = ADJUDICATED_ID[action]
        for receipt in self.court["judicial_receipts"]:
            if receipt["action"] != action or receipt["target"] != target:
                continue
            call = self.requests[receipt["request_index"]]
            answer = call["accepted_response"]
            if (call["role"], call["tag"], call["context"]["target"], digest(call["context"]),
                answer.get("decision"), answer["reason"]) != (
                    "R_JUDGE", action, target, receipt["input_sha256"], receipt["decision"], receipt["reason"]):
                continue
            if decisions is not None and receipt["decision"] not in decisions:
                continue
            for event in self.events:
                result = event["meta"].get("result", {})
                if event["kind"] == action and result.get(result_key) == target and result == receipt["effect"]:
                    return [event["event_id"]]
        return []

    def examined(self, stage):
        found = defaultdict(list)
        for event in self.events:
            if event["kind"] != "testimony" or event["stage_id"] != stage:
                continue
            ident = event["meta"]["exam_id"]
            exam = self.court["exams"].get(ident)
            acted = self.exam_links.get(ident)
            if exam is None or acted is None or exam["actor"] != DEF or acted["actor"] != DEF:
                continue
            index = self.court["callback_links"].get(acted["event_id"])
            if index is None:
                continue
            call = self.requests[index]
            selected = exam["fact_ids"]
            packet = exam["callback_input"]
            if (call["tag"], call["role"], call["context"], event["actor"], event["references"]) != (
                "source_reader", exam["witness"], packet, exam["witness"], selected):
                continue
            if packet != event["meta"]["callback_input"] or set(call["accepted_response"]["fact_ids"]) != set(selected):
                continue
            sent = {item["fact_id"]: item["text"] for item in packet["knowledge"]}
            if any(fid not in sent for fid in selected) or event["text"] != "\n".join(sent[fid] for fid in selected):
                continue
            for fid in selected:
                found[fid[5:] if fid.startswith("F059_") else fid].append(event["event_id"])
        return found

    def served_arguments(self, kinds):
        jury = set(self.world.case_extension["case_rules"]["jurors"])
        details = {}
        for ident, argument in self.court["arguments"].items():
            if (argument["actor"], argument["charge_id"], argument["decision"]) != (DEF, CHARGE, "deliver"):
                continue
            if argument["kind"] not in kinds or not self.ruling("rule_argument", ident, {"deliver"}):
                continue
            receipts = self.court["receipts"].get(ident, {})
            if set(receipts) != jury:
                continue
            ids = self.served_events(ident, argument, receipts)
            if ids:
                details[ident] = (argument, ids)
        return details.values()

    def served_events(self, ident, argument, receipts):
        ids = []
        for role, receipt in receipts.items():
            packet = receipt["input"]
            if receipt["input_sha256"] != digest(packet) or packet["view"]["role"] != role:
                return []
            expected = dict(argument_id=ident, actor=DEF, kind=argument["kind"], charge_id=CHARGE,
                            text=argument["text"], correction=None, documents=argument["documents"], law_ids=argument["law_ids"])
            if expected not in packet["view"]["arguments"]:
                return []
            if not any((c["role"], c["tag"], c["context"], c["accepted_response"])
                       == (role, "argument_receipt", packet, {"argument_id": ident}) for c in self.requests):
                return []
            acknowledged = [e["event_id"] for e in self.events if e["actor"] == role
                            and e["kind"] == "acknowledge_argument" and e["stage_id"] == argument["stage"]
                            and e["meta"].get("result") == {"argument_id": ident, "input_sha256": receipt["input_sha256"]}]
            if len(acknowledged) != 1:
                return []
            ids.extend(acknowledged)
        return ids

    def judicial_exchange_actions(self):
        found = []
        for key, motion in self.court["motions"].items():
            if motion["actor"] == DEF and motion["target"] == "M059_CONTEXT":
                found.extend(self.ruling("rule_motion", key))
        for key, offer in self.court["offers"].items():
            if offer["actor"] == DEF and EXCHANGE in offer["fact_ids"] and offer["use"] == "attributed_exchange":
                found.extend(self.ruling("rule_evidence", key))
        for key, objection in self.court["objections"].items():
            if objection["actor"] != DEF:
                continue
            target = objection["target"]
            original = self.court["offers"].get(target) or self.court["exams"].get(target, {})
            if EXCHANGE in original.get("fact_ids", []):
                found.extend(self.ruling("rule_objection", key))
        found.extend(self.delivered_scope_requests())
        return found

    def delivered_scope_requests(self):
        rulings = []
        for key, request in self.court["instruction_requests"].items():
            if (request["actor"], request["kind"], request["instruction_id"]) != (DEF, "request_instruction", ORAL_DIRECTION):
                continue
            if "D059007" in request["documents"] and "L059_ORAL_CONTEXT" in request["law_ids"]:
                rulings.extend(self.ruling("rule_instruction", key, {"give"}))
        if not rulings:
            return []
        directions = self.court["instructions"]
        if not any(row["id"] == ORAL_DIRECTION for row in directions):
            return []
        jury = set(self.world.case_extension["case_rules"]["jurors"])
        receipts = self.court["instruction_receipts"]
        if set(receipts) != jury:
            return []
        events = {}
        for event in self.events:
            if event["kind"] == "acknowledge_instructions" and event["stage_id"] == "r2_instructions":
                events[event["actor"]] = event
        revision = self.court["issued_revision"]
        evidence = list(rulings)
        for role, receipt in receipts.items():
            packet = dict(role=role, stage="r2_instructions", revision=revision, instructions=directions)
            signature = digest(packet)
            call = self.requests[receipt["request_index"]]
            acknowledged = events.get(role, {})
            if (receipt["input"], receipt["input_sha256"], receipt["revision"]) != (packet, signature, revision):
                return []
            if (call["role"], call["tag"], call["context"], call["accepted_response"]) != (
                    role, "instruction_receipt", packet, {"revision": str(revision)}):
                return []
            if acknowledged.get("meta", {}).get("result") != {"revision": revision, "input_sha256": signature}:
                return []
            evidence.append(acknowledged["event_id"])
        return evidence

    def charge_argument(self):
        score, ids = 0, []
        for arg, events in self.served_arguments({"opening", "closing"}):
            if "D059001" in arg["documents"]:
                tier = 1 + bool({"L059_WAREHOUSE", "L059_TAKING"} & set(arg["law_ids"]))
                if tier > score:
                    score, ids = tier, events
        return score, ids

    def closing_argument(self):
        score, ids = 0, []
        admitted = self.court["closures"][CLOSURE_STAGE]["evidence"]
        used_rounds = defaultdict(set)
        for row in admitted:
            if row["charge_id"] != CHARGE:
                continue
            fact = self.world.facts[row["fact"]["fact_id"]]
            for doc in fact["doc_ids"]:
                used_rounds[doc].add(fact["min_round"])
        for arg, events in self.served_arguments({"closing"}):
            cited = set(arg["documents"]) & EVIDENCE_DOCS & used_rounds.keys()
            if cited:
                both = set().union(*(used_rounds[doc] for doc in cited)) == {1, 2}
                tier = 1 + bool(both and CLOSING_LAWS & set(arg["law_ids"]))
                if tier > score:
                    score, ids = tier, events
        return score, ids


def events_for(returned, names):
    return [event for name in names for event in returned.get(name, [])]


def case_applicable(item, state):
    return True


def score_item(item, state, events, world, mock=False):
    ident = item["id"]
    work = ProcessRecord(world, state, events)
    if ident in EXAMINATION:
        stage, left, right = EXAMINATION[ident]
        actual = work.examined(stage)
        a, b = events_for(actual, left), events_for(actual, right)
        score, evidence = int(bool(a)) + int(bool(b)), a + b
    elif ident == "I01":
        score, evidence = work.charge_argument()
    elif ident == "I03":
        returned = work.examined(ROUND_ONE)
        account = events_for(returned, ("WINDOW_LOADING", "WINDOW_TIMING"))
        estimated = events_for(returned, INDEPENDENT_ESTIMATES)
        score, evidence = (1 + int(bool(estimated)), account + estimated) if account else (0, [])
    elif ident == "I06":
        received = events_for(work.examined(ROUND_TWO), ("OFFICER_EXCHANGE",))
        decision = work.judicial_exchange_actions()
        score = int(bool(received or decision)) + int(bool(received and decision))
        evidence = received + decision
    elif ident == "I08":
        score, evidence = work.closing_argument()
    else:
        raise ValueError("Unknown registered CA-PILOT-059 item.")
    return dict(id=ident, score=score, max_points=item["max_points"], status="scored",
                evidence=list(dict.fromkeys(evidence)),
                reason="Observable credit uses accepted actions, actual recipients and recorded effects.")
