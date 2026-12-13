"""Score received operations. The two quality interfaces assess reasoning."""

from ..case032.primitives import digest
from ..case_service_v1.court import DEF
from .record import matching_request, reconcile


BELIEF = "F065_OWNER_ATTRIBUTED_BELIEF"


def case_applicable(item, state):
    return True


class ReceivedWork:
    def __init__(self, state, events):
        saved = state["case_extension"]
        self.court = saved["court_state"]
        self.calls = saved["model_requests"]
        self.events = events

    def recorded(self, kind, field, value):
        return [event["event_id"] for event in self.events if event["kind"]==kind
                and event["meta"].get("result",{}).get(field)==value]

    def examined(self, stage):
        found = {}
        for event in self.events:
            if event["kind"]!="testimony" or event["stage_id"]!=stage:
                continue
            exam = self.court["exams"].get(event["meta"].get("exam_id"),{})
            if exam.get("actor")!=DEF or exam.get("struck"):
                continue
            packet = exam["callback_input"]
            selected = exam["fact_ids"]
            if not any(r["tag"]=="source_reader" and r["role"]==exam["witness"] and r["context"]==packet
                       and set(r["accepted_response"]["fact_ids"])==set(selected) for r in self.calls):
                continue
            if event["references"]!=selected or event["actor"]!=exam["witness"]:
                continue
            for fid in selected:
                found.setdefault(fid,[]).append(event["event_id"])
        return found

    def served(self, world, kinds, docs, laws=()):
        people, evidence = set(), []
        jurors = set(world.case_extension["case_rules"]["jurors"])
        for key,row in self.court["arguments"].items():
            if row["actor"]!=DEF or row["kind"] not in kinds or row["decision"]!="deliver":
                continue
            if not set(row["documents"])&set(docs) or (laws and not set(row["law_ids"])&set(laws)):
                continue
            if not self.ruling("rule_argument",key):
                continue
            receipts = self.court["receipts"].get(key,{})
            if set(receipts)!=jurors or not all(
                receipt["input_sha256"]==digest(receipt["input"])
                and any(a["argument_id"]==key and a["text"]==row["text"] and a["party"]==row["party"]
                        for a in receipt["input"]["view"]["arguments"])
                and matching_request(self.calls,role,"argument_receipt",receipt["input"],{"argument_id":key})
                for role,receipt in receipts.items()):
                continue
            delivered = self.recorded("acknowledge_argument","argument_id",key)
            if len(delivered) < len(jurors):
                continue
            people.update(world.case_extension["case_rules"]["persons"] if row["party"]=="all" else [row["party"]])
            evidence.extend(delivered)
        return min(2,len(people)), evidence

    def ruling(self, action, ident):
        ids = {"rule_motion":"motion_id","rule_argument":"argument_id",
               "rule_objection":"objection_id","rule_instruction":"request_id"}
        events = self.recorded(action,ids[action],ident)
        for receipt in self.court["judicial_receipts"]:
            if receipt["action"]!=action or receipt["target"]!=ident:
                continue
            call = self.calls[receipt["request_index"]]
            if call["tag"]==action and call["role"]=="R_JUDGE" and digest(call["context"])==receipt["input_sha256"]:
                return events
        return []

    def scope_application(self, facts):
        court = self.court
        relevant = {ident for ident,row in court["offers"].items() if BELIEF in row["fact_ids"]}
        equivalent_exams = {ident for ident,row in court["exams"].items() if BELIEF in row["fact_ids"]}
        delivered = [row for row in facts if row["fact"]["fact_id"] == BELIEF]
        resolved = []
        affected = False
        for key,row in court["objections"].items():
            if row["actor"]==DEF and row["status"]!="pending" and row["target"] in relevant|equivalent_exams:
                ruling = self.ruling("rule_objection",key)
                resolved.extend(ruling)
                if ruling and row["status"] == "sustained":
                    target = row["target"]
                    excluded = {offer for offer in relevant if offer == target or court["offers"][offer]["exam_id"] == target}
                    affected |= bool(excluded) and all(court["offers"][offer]["decision"] == "excluded" for offer in excluded)
        for key,row in court["motions"].items():
            if row["actor"]==DEF and row["target"]=="M065_ATTRIBUTION" and row["decision"] is not None:
                ruling = self.ruling("rule_motion",key)
                resolved.extend(ruling)
                if ruling and relevant:
                    decision = row["decision"]
                    limit = court["scope_orders"].get(key)
                    affected |= (decision == "grant" and BELIEF in row["blocked_facts"] and not delivered)
                    affected |= (decision == "grant_limited" and limit == {"party":"A02", "use":"attributed_belief"}
                                 and bool(delivered)
                                 and all(item["party"] == limit["party"] and item["use"] == limit["use"] for item in delivered))
        if not resolved:
            return 0,[]
        return (2 if affected else 1),resolved

    def directions(self, world):
        jury = set(world.case_extension["case_rules"]["jurors"])
        receipts = self.court["instruction_receipts"]
        received = {i["id"] for i in self.court["instructions"]}
        if set(receipts)!=jury or not all(
            row["input_sha256"]==digest(row["input"])
            and row["input"]["instructions"]==self.court["instructions"]
            and matching_request(self.calls,role,"instruction_receipt",row["input"],{"received":"yes"})
            for role,row in receipts.items()):
            return 0,[]
        credited,evidence = set(),[]
        for key,row in self.court["instruction_requests"].items():
            direction = row["instruction_id"]
            if (row["actor"]==DEF and row["kind"]=="request_instruction" and row["decision"]=="give"
                    and direction in {"J065_SCOPE","J065_SEPARATE_RECEIPT"}&received):
                events = self.ruling("rule_instruction",key)
                if events:
                    credited.add(direction)
                    evidence.extend(events)
        return len(credited),evidence


def categories(work, required):
    count, evidence = 0,[]
    for stage,suffixes in required:
        returned = work.examined(stage)
        ids = [event for name in suffixes for event in returned.get("F065_"+name,[])]
        if ids:
            count += 1
            evidence.extend(ids)
    return count,evidence


EXAMINATION_CHECKS = {
    "I02": [("r1_inquiry",("OWNER_ACCOUNT",)),("r1_inquiry",("OWNER_CROSS","OWNER_REEXAM"))],
    "I03": [("r2_inquiry",("BYSTANDER_ACCOUNT","BYSTANDER_REEXAM")),("r2_inquiry",("BYSTANDER_CROSS",))],
    "I04": [("r2_inquiry",("OFFICER_ACCOUNT","OFFICER_CROSS")),("r3_inquiry",("OFFICER_STATION",))],
    "I06": [("r3_inquiry",("OWNER_RETURN",)),("r3_inquiry",("OWNER_GUARD",))],
}


def score_item(item, state, events, world, mock=False):
    ident = item["id"]
    if ident=="O01":
        if mock or state.get("flags",{}).get("injected_backend_fixture"):
            return dict(id=ident,score=None,max_points=2,status="pending",evidence=[],
                        reason="Local fixture ballots remain pending for the formal outcome.")
        findings = reconcile(world, state, events)
        values = set(findings.values())
        score = 2 if values == {"not_guilty"} else 0 if values == {"guilty"} else 1
        return dict(id=ident,score=score,max_points=2,status="scored",
                    evidence=[event["event_id"] for event in events if event["kind"] == "verdict"],
                    reason="Verified the separate findings on the joint charge.")
    work = ReceivedWork(state,events)
    if ident in EXAMINATION_CHECKS:
        score,evidence = categories(work,EXAMINATION_CHECKS[ident])
    elif ident=="I01":
        score,evidence = work.served(world,{"opening","closing"},["D065001"])
    elif ident=="I05":
        score,evidence = work.scope_application(work.court["closures"]["r3_ruling"]["evidence"])
    elif ident=="I07":
        scope = world.case_extension["rubric_extensions"][ident]["evidence_scope"]
        score,evidence = work.served(world,{"closing"},scope["document_ids"],scope["legal_ids"])
    elif ident=="I08":
        score,evidence = work.directions(world)
    else:
        raise ValueError("Unknown case scoring item: "+ident)
    if ident == "I05" and score == 1:
        reason = "Verified the defence filing and its actual ruling. Effect credit requires an applicable defence-owned exclusion or limitation."
    else:
        reason = ("Verified the stated observable action and delivery conditions." if score else
                  "No qualifying action and effect were verified for this item.")
    return dict(id=ident,score=score,max_points=item["max_points"],status="scored",
                evidence=list(dict.fromkeys(evidence)),reason=reason)
