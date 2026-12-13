"""Case-specific observable points for the common 005/006 grading frame."""

from collections import defaultdict

from ..case032.primitives import digest
from ..case_service_v1.court import DEF, JUDGE
from .court import COUNT, DIRECTED, FINAL_CLOSE, INSTRUCTION_USES, STATE_CLOSE, did, fid


class ProcessRecord:
    def __init__(self, state, journal):
        extension = state.get("case_extension", {})
        self.court = extension.get("court_state", {})
        self.calls = extension.get("model_requests", [])
        self.links = self.court.get("callback_links", {})
        self.native = [r for r in self.court.get("events", []) if r["kind"] == "accepted_action"]
        self.independent = {}
        for event, row in zip(self.native, [r for r in journal if r["kind"] == "action"]):
            if (row["actor"], row["stage_id"], row["meta"]["parameters"]) == (event["actor"], event["stage"], event["data"]):
                self.independent[event["event_id"]] = row["event_id"]
        self.answers = defaultdict(set)
        testimony = {r["meta"]["exam_id"]: r for r in journal if r["kind"] == "testimony"}
        for exam, action in zip(self.court.get("exams", {}).values(), self.events("examine")):
            reply = self.callback(action, "source_reader", exam["witness"])
            delivered = testimony.get(exam["exam_id"])
            if not reply or not delivered or exam.get("struck") or exam["actor"] != DEF or action["actor"] != DEF:
                continue
            if (reply["context"] == exam["callback_input"] and delivered["references"] == exam["fact_ids"]
                    and set(exam["fact_ids"]) <= set(reply["accepted_response"]["fact_ids"])):
                for fact in exam["fact_ids"]:
                    self.answers[fact].add(delivered["event_id"])

    def events(self, action):
        return [e for e in self.native if e["data"]["action"] == action and e["event_id"] in self.independent]

    def callback(self, event, tag, role):
        index = self.links.get(event["event_id"])
        if type(index) is not int or not 0 <= index < len(self.calls) or event["event_id"] not in self.independent:
            return None
        call = self.calls[index]
        if (call["role"], call["tag"]) != (role, tag):
            return None
        if tag != "source_reader" and (digest(call["context"]) != event["data"].get("analysis", {}).get("input_sha256")
                or any(event["data"].get(k) != v for k, v in call["accepted_response"].items())):
            return None
        return call

    def ruling(self, kind, target, row, keys):
        for event in self.events(kind):
            action = event["data"]
            if action["target"] != target or action.get("decision") != row.get("decision"):
                continue
            call = self.callback(event, kind, JUDGE)
            if call is None:
                continue
            packet = call["context"]
            if (packet["target"] == target and all(packet["target_record"].get(k) == row.get(k) for k in keys)
                    and set(row.get("documents", [])) <= {d["doc_id"] for d in packet["documents"]}
                    and set(row.get("law_ids", [])) <= {law["legal_id"] for law in packet["law"]}):
                return call
        return None

    def served(self, kind):
        seats = set(self.court.get("votes", {})) or {f"R_JUROR_{n}" for n in range(1, 13)}
        result = []
        for identifier, row in self.court.get("arguments", {}).items():
            if (row["kind"], row["actor"], row["decision"]) != (kind, DEF, "deliver"):
                continue
            ruling = self.ruling("rule_argument", identifier, row, ("text", "charge_id", "documents", "law_ids", "fact_ids"))
            if not ruling:
                continue
            received = set()
            for event in self.events("acknowledge_argument"):
                if event["data"]["target"] != identifier:
                    continue
                request = self.callback(event, "argument_receipt", event["actor"])
                if request and any(arg["argument_id"] == identifier and arg["text"] == row["text"]
                                   and arg["fact_ids"] == row["fact_ids"] and arg["documents"] == row["documents"]
                                   for arg in request["context"]["view"]["arguments"]):
                    received.add(event["actor"])
            if received != seats:
                continue
            filing = next((e for e in self.events(kind) if e["actor"] == DEF and e["stage"] == row["stage"]
                           and e["data"]["reason"] == row["text"] and e["data"].get("documents", []) == row["documents"]
                           and e["data"].get("law_ids", []) == row["law_ids"]), None)
            if filing is not None:
                result.append((row, self.independent[filing["event_id"]]))
        return result

    def motions(self, *types):
        result = []
        for (identifier, row), filing in zip(self.court.get("motions", {}).items(), self.events("file_motion")):
            if row["actor"] != DEF or filing["actor"] != DEF or row["target"] not in types:
                continue
            if self.ruling("rule_motion", identifier, row, ("actor", "charge_id", "target", "reason", "documents", "law_ids")):
                result.append((row, self.independent[filing["event_id"]]))
        return result

    def attached_offers(self):
        facts = defaultdict(set)
        filed = [e for e in self.native if e["data"]["action"] in {"offer_exhibit", "offer_document"}]
        for (identifier, row), filing in zip(self.court.get("offers", {}).items(), filed):
            if row["decision"] != "admitted" or row["actor"] != DEF or filing["actor"] != DEF:
                continue
            event_id = self.independent.get(filing["event_id"])
            if event_id and self.ruling("rule_evidence", identifier, row, ("actor", "fact_ids", "documents", "use", "charge_id")):
                for fact in row["fact_ids"]:
                    facts[fact].add(event_id)
        return facts

    def instructions(self):
        issued = self.court.get("instructions", [])
        retained = self.court.get("instruction_receipts", {})
        seats = set(self.court.get("votes", {}))
        received = set()
        for event in self.events("acknowledge_instructions"):
            role = event["actor"]
            call = self.callback(event, "instruction_receipt", role)
            if call and call["context"] == retained.get(role):
                packet = call["context"]
                if packet["role"] == role and packet["revision"] == self.court["issued_revision"] and packet["instructions"] == issued:
                    received.add(role)
        delivered_ids = {rule["id"] for rule in issued} if len(seats) == 12 and received == seats else set()
        result = []
        for (identifier, row), filing in zip(self.court.get("instruction_requests", {}).items(),
                                             [e for e in self.native if e["data"]["action"] in {"request_instruction", "object_instruction"}]):
            filing_id = self.independent.get(filing["event_id"])
            if row["actor"] != DEF or filing["actor"] != DEF or not filing_id:
                continue
            fields = ("actor", "instruction_id", "kind", "reason", "documents", "law_ids")
            if self.ruling("rule_instruction", identifier, row, fields):
                direction = row["instruction_id"]
                result.append((direction, row["decision"] == "give" and direction in delivered_ids, filing_id))
        return result


def case_applicable(item, state):
    court = state.get("case_extension", {}).get("court_state", {})
    return not (item["id"] == "I06" and COUNT in court.get("findings", {}) and STATE_CLOSE in state.get("completed_stages", []))


def score_item(item, state, events, world, mock=False):
    key = item["id"]
    record = ProcessRecord(state, events)
    offers = record.attached_offers()
    closing = record.served("closing")

    def used(*codes):
        ids = {fid(code) for code in codes}
        submitted = {event_id for row, event_id in closing if ids & set(row["fact_ids"])}
        for fact in ids:
            submitted |= record.answers[fact] | offers[fact]
        return submitted

    def motion_ids(*types, decision=None):
        return {event for row, event in record.motions(*types) if decision is None or row["decision"] == decision}

    if key == "I01":
        rows = record.served("opening") + record.motions("M061_FACE")
        entries = [(row, event_id) for row, event_id in rows if did(1) in row["documents"] or {"L061_OFFENSE", "L061_COUNT"} & set(row["law_ids"])]
        ids = {event for _, event in entries}
        full = any(did(1) in row["documents"] and {"L061_OFFENSE", "L061_COUNT"} <= set(row["law_ids"]) for row, _ in entries)
    elif key == "I02":
        appointment = used("P57", "P18", "P09", "P58", "P22")
        oath = used("P07", "P05")
        limited = motion_ids("M061_OFFICE", decision="grant_limited")
        ids, full = appointment | oath | limited, bool(appointment and oath or (appointment or oath) and limited)
    elif key == "I03":
        original, recount = used("P10", "P13"), used("P11", "P14")
        for row, event in record.motions("M061_RETURN"):
            if {did(5), did(7)} & set(row["documents"]):
                original.add(event)
            if {did(6), did(8)} & set(row["documents"]):
                recount.add(event)
        ids, full = original | recount, bool(original and recount)
    elif key == "I04":
        direct = used("P23", "P24")
        limits = used("P25", "P26", "P40")
        readout = used("P16", "P17", "P27", "P41")
        ids, full = direct | limits | readout, bool(direct and (limits or readout) or limits and readout)
    elif key == "I05":
        numbers = used("P31", "P32", "P33", "P49")
        prior_break = used("P48")
        observation = used("P23", "P24", "P25", "P26")
        live_break = used("P46", "P66")
        report, denial = used("P47", "P62"), used("P42", "P43", "P50")
        ids = numbers | prior_break | live_break | report | denial
        if ids:
            ids |= observation
        full = bool(numbers and observation or prior_break and live_break or report and denial or used("P46") and used("P43"))
    elif key == "I06":
        transfer, adverse = used("P44", "P45"), used("P51", "P52", "P35", "P36")
        instruction = {e for identifier, issued, e in record.instructions() if identifier == "J061_CUSTODY" and issued}
        ids, full = transfer | adverse | instruction, bool(transfer and adverse)
    elif key == "I07":
        supported_closings = [(row, event) for row, event in closing if row["fact_ids"] and "L061_PROOF" in row["law_ids"]]
        support = {event for _, event in supported_closings}
        facts_argued = {fact for row, _ in supported_closings for fact in row["fact_ids"]}
        evidence = record.court.get("closures", {}).get(FINAL_CLOSE, {}).get("evidence", [])
        uses_argued = {row["use"] for row in evidence if row["charge_id"] == COUNT and row["fact"]["fact_id"] in facts_argued}
        instructions = record.instructions()
        use_direction = any(issued and INSTRUCTION_USES.get(identifier, set()) & uses_argued
                            for identifier, issued, _ in instructions)
        orders = motion_ids(DIRECTED)
        valid_disposition = COUNT in record.court.get("findings", {}) and bool(motion_ids(DIRECTED, decision="grant"))
        ids = support | orders | {e for _, _, e in instructions}
        full = use_direction or valid_disposition
    elif key == "I08":
        disposition = motion_ids(DIRECTED)
        ids = {event for _, event in closing} | disposition
        full = any(row["fact_ids"] and row["documents"] and {"L061_OFFENSE", "L061_PROOF"} <= set(row["law_ids"])
                   for row, _ in closing) or bool(record.court.get("findings") and motion_ids(DIRECTED, decision="grant"))
    else:
        raise ValueError("Unknown 061 process criterion.")
    return dict(id=key, score=int(bool(ids)) + int(full), max_points=item["max_points"], status="scored", evidence=sorted(ids),
                reason="The observable score uses actual defense actions and their received or reviewed effects.")
