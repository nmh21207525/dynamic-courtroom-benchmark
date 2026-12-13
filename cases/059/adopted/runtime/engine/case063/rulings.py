"""Reconcile the judge's received applications with the recorded courtroom effects."""

from collections import Counter, defaultdict, deque
import json

from ..case032.primitives import digest
from .access import JUDGE, SummonsAccess
from .court import apply_scope_orders, missing_proof
from .judicial_inputs import attachment_ids, challenged_input, current_directions, direction_sources, document_input, law_input


REQUEST_TAGS = {
    "rule_evidence", "rule_directed_count", "rule_case_motion", "rule_objection",
    "rule_argument", "rule_instruction", "issue_instructions", "answer_clarification",
}
RESULT_KINDS = (REQUEST_TAGS - {"rule_directed_count", "rule_case_motion"}) | {"rule_motion"}
SUBMISSIONS = {
    "offer_exhibit": ("offers", "offer_id"), "file_motion": ("motions", "motion_id"),
    "opening": ("arguments", "argument_id"), "closing": ("arguments", "argument_id"),
    "prosecution_statement": ("arguments", "argument_id"), "object": ("objections", "objection_id"),
    "request_instruction": ("instruction_requests", "request_id"),
    "object_instruction": ("instruction_requests", "request_id"), "ask_judge": ("clarifications", "request_id"),
}
JOURNAL_KINDS = {"offer_exhibit": "exhibit_offered", "file_motion": "motion_filed"}
INDEXED_RESULTS = {*RESULT_KINDS, *SUBMISSIONS, *JOURNAL_KINDS.values(), "close_evidence"}


def pending(row, **changes):
    return {**{key: value for key, value in row.items() if key not in ("ruling_reason", "effect")}, **changes}


class RulingReview:
    def __init__(self, world, court, requests, journal):
        self.court = court
        sources = world.case_extension
        self.charges = sources["case_rules"]["charges"]
        motion_rules = json.loads((world.case / "world/motion_rules.json").read_bytes())
        self.motion_routes = {row["motion_id"]: row for row in motion_rules}
        self.documents = sources["document_extensions"]
        self.access = SummonsAccess(world.case, object())
        deck = json.loads((world.case / "world/jury_instructions.json").read_bytes())
        self.directions = {row["id"]: row for row in deck["instructions"]}
        self.callbacks = defaultdict(deque)
        for row in requests:
            if row["role"] == JUDGE and row["tag"] in REQUEST_TAGS:
                view = row["context"]
                key = view.get("motion_id", view.get("target"))
                self.callbacks[(row["tag"], view["stage"], key)].append(row)
        self.journal = journal
        self.positions = {
            row["meta"]["source_event"]: i for i, row in enumerate(journal)
            if row["kind"] in INDEXED_RESULTS and "source_event" in row["meta"]
        }
        self.tool_results = Counter(
            (row["stage_id"], row["references"][0], row["text"])
            for row in journal if row["actor"] == JUDGE and row["kind"] in {"tool_result", "read_document", "read_law"}
        )
        self.offers = {}
        self.arguments = {}
        self.proof_orders = {}
        self.scope_orders = {}
        self.dispositions = {}
        self.requests = {}
        self.objections = set()
        self.struck = set()
        self.issued = []
        self.revision = None
        self.answers = {}
        self.closed_at = {}
        self.opened = set()
        self.law_reads = set()
        self.heard = defaultdict(list)
        self.disclosed = set(world.manifest["initial_documents"])

    def paired_action(self, raw, action):
        i = self.positions[raw["event_id"]]
        record, submission = self.journal[i], self.journal[i - 1]
        native_kind = JOURNAL_KINDS.get(raw["kind"], raw["kind"])
        if not (i > 0 and record["kind"] == native_kind and record["actor"] == submission["actor"] == raw["actor"]
                and record["stage_id"] == submission["stage_id"] == raw["stage"]
                and record["meta"]["result"] == raw["data"] and submission["kind"] == "action"
                and submission["meta"]["parameters"] == action):
            raise ValueError("The court decision is not paired to its accepted journal action.")

    def read_source(self, stage, kind, target):
        if kind == "read_document":
            if target not in self.disclosed or self.access.order[self.documents[target]["stage_id"]] > self.access.order[stage]:
                return False
            text = self.access.paths[target].read_text(encoding="utf8")
            observed = self.opened
        else:
            text = self.access.laws[target]["text"]
            observed = self.law_reads
        receipt = (stage, target, text)
        if not self.tool_results[receipt]:
            return False
        self.tool_results[receipt] -= 1
        observed.add(target)
        return True

    def attachments(self, context, records, law_field="cited_laws"):
        documents, laws = attachment_ids(*records)
        return (
            set(laws) <= self.law_reads
            and context[law_field] == [law_input(self.access, law) for law in laws]
            and context["cited_documents"] == [document_input(self.access, doc, self.opened, self.heard) for doc in documents]
        )

    def challenged(self, key):
        if key in self.arguments:
            status = self.arguments[key]
            decision, correction = status if status is not None else (None, None)
            return pending(self.court["arguments"][key], decision=decision, correction=correction)
        if key in self.offers:
            status = self.offers[key]
            record = pending(self.court["offers"][key], decision=status[0] if status else None)
            if status:
                record["ruling_reason"] = status[1]
            return record
        record = challenged_input(self.court["exams"][key])
        if key not in self.struck:
            record.pop("struck", None)
        return record

    def decision_inputs(self, tag, context, submitted, live):
        records = [submitted]
        if tag == "rule_objection":
            challenged = self.challenged(submitted["target"])
            expected = [self.access.fact_view(key) for key in challenged.get("fact_ids", [])]
            if context["challenged_record"] != challenged or context["challenged_fact_views"] != expected:
                return False
            records.append(challenged)
        elif tag == "rule_evidence":
            if context["offered_fact_views"] != [self.access.fact_view(key) for key in submitted["fact_ids"]]:
                return False
        elif tag == "rule_instruction":
            direction = self.directions[submitted["instruction_id"]]
            if context["direction"] != direction:
                return False
            records.append(direction_sources([direction]))
        elif tag == "issue_instructions":
            deck = current_directions(self.directions.values(), self.requests.values(), live)
            if context["directions"] != deck:
                return False
            records.append(direction_sources(deck))
        return self.attachments(context, records)

    def match(self, raw, action, tag, submitted):
        self.paired_action(raw, action)
        role = raw["actor"]
        kind, stage, key = raw["kind"], raw["stage"], action.get("target")
        if role != JUDGE or action["action"] != kind:
            return False
        queue = self.callbacks[(tag, stage, key)]
        if not queue:
            return False
        receipt = queue.popleft()
        context, response = receipt["context"], receipt["accepted_response"]
        expected = {k: action[k] for k in ("reason", "decision") if k in action}
        live = [count for count in self.charges if count not in self.dispositions]
        combined = {**expected, **action.get("analysis", {})}
        if context["role"] != JUDGE or context["live_counts"] != live or response != combined:
            return False
        if tag in {"rule_directed_count", "rule_case_motion"}:
            source = {"law_ids": self.motion_routes[submitted["target"]]["legal_ids"]}
            return context["motion"] == submitted and self.attachments(context, [source, submitted], "authority")
        return (context["action"] == kind and context["target"] == key and context["submitted"] == submitted
                and self.decision_inputs(tag, context, submitted, live))

    def motion(self, raw, action):
        outcome, stage = raw["data"], raw["stage"]
        key = outcome["motion_id"]
        motion = self.court["motions"][key]
        count = motion["charge_id"]
        direct = motion["target"] == f"M063_DIRECT_{count}"
        tag = "rule_directed_count" if direct else "rule_case_motion"
        queue = self.callbacks[(tag, stage, key)]
        context = queue[0]["context"] if queue else {}
        if (key != action["target"] or count != outcome["charge_id"] or count not in self.charges
                or motion["decision"] != outcome["decision"] or motion["ruling_reason"] != outcome["court_reason"]
                or not self.match(raw, action, tag, pending(motion, decision=None))):
            return False
        closure = self.court["closures"].get(stage)
        closed_before_decision = "closed_record_sha256" in outcome
        if closed_before_decision:
            if closure is None or context["closed_count_record"] != closure or outcome["closed_record_sha256"] != closure["sha256"]:
                return False
        elif context["closed_count_record"] is not None:
            return False
        if not direct:
            effect = outcome.get("scope_effect")
            if outcome["decision"] == "deny":
                return effect is None
            restored = {
                "motion": motion["target"], "charge_id": count, "remedy": action["analysis"]["remedy"],
            }
            if restored["remedy"] == "exclude_offered_record":
                offered = action["analysis"]["offer_id"]
                if offered not in self.offers or self.court["offers"][offered]["charge_id"] != count:
                    return False
                restored["offer_id"] = offered
                self.offers[offered] = ("excluded", action["reason"])
            self.scope_orders[key] = restored
            return effect == restored
        if not closed_before_decision or motion["stage"] != stage or count in self.dispositions:
            return False
        summons = self.charges[count]["order_document"]
        summons_fact, = self.documents[summons]["document_fact_ids"]
        gaps = missing_proof(closure, count, summons_fact, self.scope_orders.values())
        if context["available_missing_predicates"] != gaps:
            return False
        self.proof_orders[key] = outcome
        if outcome["decision"] == "grant":
            predicate = action["analysis"]["predicate"]
            if predicate not in gaps or outcome.get("missing_predicate") != predicate or outcome["case_disposition"] != "not_guilty":
                return False
            self.dispositions[count] = outcome
            return True
        return outcome["decision"] == "deny" and outcome["case_disposition"] == "none"

    def resolve_objection(self, raw, action):
        decision = raw["data"]
        key = decision["objection_id"]
        record = self.court["objections"][key]
        if (key in self.objections or key != action["target"] or record["status"] != decision["decision"]
                or record["ruling_reason"] != action["reason"] or record["effect"] != decision["effect"]
                or not self.match(raw, action, "rule_objection", pending(record, status="pending"))):
            return False
        self.objections.add(key)
        if decision["decision"] == "overruled":
            return decision["effect"] == "none"
        challenged = record["target"]
        if challenged in self.offers:
            self.offers[challenged] = ("excluded", action["reason"])
            return decision["effect"] == "excluded_offer"
        if challenged in self.arguments:
            self.arguments[challenged] = ("exclude", action["reason"])
            return decision["effect"] == "withheld_or_withdrawn_argument_with_correction"
        if challenged not in self.court["exams"]:
            return False
        self.struck.add(challenged)
        for offered in self.offers:
            if self.court["offers"][offered]["exam_id"] == challenged:
                self.offers[offered] = ("excluded", action["reason"])
        return decision["effect"] == "struck_answer_and_related_offers"

    def resolve(self, raw, action):
        kind, data = raw["kind"], raw["data"]
        key, reason = action.get("target"), action["reason"]
        if kind == "rule_motion":
            return self.motion(raw, action)
        if kind == "rule_objection":
            return self.resolve_objection(raw, action)
        if kind == "rule_evidence":
            record = self.court["offers"][key]
            expected = {"offer_id": key, "decision": action["decision"], "phase": record["phase"],
                        "permitted_use": record["use"], "fact_ids": record["fact_ids"]}
            if data != expected or self.offers[key] is not None or not self.match(raw, action, kind, pending(record, decision=None)):
                return False
            self.offers[key] = (expected["decision"], reason)
            return True
        if kind == "rule_argument":
            record = self.court["arguments"][key]
            chosen = action["decision"]
            if (data["argument_id"] != key or data["decision"] != chosen or self.arguments[key] is not None
                    or not self.match(raw, action, kind, pending(record, decision=None, correction=None))):
                return False
            self.arguments[key] = (chosen, reason if chosen == "exclude" else None)
            return True
        if kind == "rule_instruction":
            request = self.court["instruction_requests"][key]
            if key in self.requests or not self.match(raw, action, kind, pending(request, decision=None)):
                return False
            if data != {"request_id": key, "decision": request["decision"], "reissue_required": True} or request["ruling_reason"] != reason:
                return False
            self.requests[key] = request
            return True
        if kind == "answer_clarification":
            question = self.court["clarifications"][key]
            if (key in self.answers or data["request_id"] != key or data["answer"] != question["answer"]
                    or question["answer"] != reason or not self.match(raw, action, kind, pending(question, answer=None))):
                return False
            self.answers[key] = reason
            return True
        if key is not None or not self.match(raw, action, kind, {}):
            return False
        withdrawn = {r["instruction_id"] for r in self.requests.values() if r["decision"] == "withdraw"}
        self.issued = [item for name, item in self.directions.items() if name not in withdrawn]
        self.revision = len(self.requests)
        return data == {"instruction_ids": [item["id"] for item in self.issued], "revision": self.revision}

    def record_submission(self, event, action):
        self.paired_action(event, action)
        kind, data = event["kind"], event["data"]
        group, key_field = SUBMISSIONS[kind]
        key = data[key_field]
        row = self.court[group][key]
        cited_field = "cited_documents" if group == "offers" else "documents"
        reason_field = {"arguments": "text", "clarifications": "question"}.get(group, "reason")
        if (row["actor"] != event["actor"] or row.get("stage", event["stage"]) != event["stage"]
                or row[reason_field] != action["reason"]
                or row[cited_field] != action.get("documents", []) or row["law_ids"] != action.get("law_ids", [])):
            return False
        if "charge_id" in row and row["charge_id"] != action["charge_id"]:
            return False
        if group in {"motions", "objections"} and row["target"] != action["target"]:
            return False
        if group == "objections" and row["basis"] != action["basis"]:
            return False
        if group == "instruction_requests" and (row["instruction_id"] != action["target"] or row["kind"] != kind):
            return False
        if group == "offers":
            if row["use"] != action["use"]:
                return False
            if row["exam_id"] is None:
                document = action["target"]
                if row["documents"] != [document] or row["fact_ids"] != self.documents[document]["document_fact_ids"]:
                    return False
            else:
                exam = self.court["exams"][row["exam_id"]]
                if (row["exam_id"] != action["exam_id"] or row["documents"] != exam["documents"]
                        or row["fact_ids"] != action["fact_ids"] or not set(row["fact_ids"]) <= set(exam["fact_ids"])):
                    return False
            self.offers[key] = None
        if group == "arguments":
            if row["kind"] != kind:
                return False
            self.arguments[key] = None
        return True

    def proof_closure(self, event, action):
        self.paired_action(event, action)
        stage = event["stage"]
        if stage in self.closed_at:
            return False
        evidence = []
        for key, status in self.offers.items():
            offer = self.court["offers"][key]
            if not status or status[0] != "admitted" or offer["phase"] != "merits":
                continue
            evidence.extend({
                "offer_id": key, "charge_id": offer["charge_id"], "use": offer["use"],
                "fact": self.access.fact_view(fact), "source_role": offer["witness"],
            } for fact in offer["fact_ids"])
        apply_scope_orders(evidence, self.court["offers"], self.scope_orders.values())
        record = {"evidence": evidence, "sha256": digest(evidence)}
        if event["data"] != {"stage": stage, "sha256": record["sha256"], "evidence_count": len(evidence)}:
            return False
        self.closed_at[stage] = record
        return record == self.court["closures"][stage]

    def verify(self):
        events = self.court["events"]
        for i, event in enumerate(events):
            kind, data = event["kind"], event["data"]
            if kind == "accepted_action" and event["actor"] == JUDGE and data["action"] in {"read_law", "read_document"}:
                if not self.read_source(event["stage"], data["action"], data["target"]):
                    return False
            elif kind == "accepted_action" and data["action"] == "request_discovery":
                document = data["target"]
                if document not in self.disclosed and not any(
                    item["stage"] == event["stage"] and document in item["document_ids"]
                    and item["reason"] == "single_valid_counsel_request"
                    for item in self.court["access"]["disclosure_events"]
                ):
                    return False
                self.disclosed.add(document)
            elif kind == "examine":
                for fact in data["facts"]:
                    key = fact["fact_id"]
                    if fact != self.access.fact_view(key):
                        return False
                    for doc in self.access.facts[key]["doc_ids"]:
                        if key not in self.heard[doc]:
                            self.heard[doc].append(key)
            elif kind in RESULT_KINDS | SUBMISSIONS.keys() | {"close_evidence"}:
                if not i or events[i - 1]["kind"] != "accepted_action":
                    return False
                action = events[i - 1]["data"]
                handler = self.record_submission if kind in SUBMISSIONS else self.proof_closure if kind == "close_evidence" else self.resolve
                if action["action"] != kind or not handler(event, action):
                    return False
        offer_effects = {k: (r["decision"], r.get("ruling_reason")) for k, r in self.court["offers"].items()}
        argument_effects = {k: (r["decision"], r.get("correction")) for k, r in self.court["arguments"].items()}
        return (
            self.offers == offer_effects and self.arguments == argument_effects
            and self.scope_orders == self.court["scope_orders"] and self.proof_orders == self.court["proof_orders"]
            and self.dispositions == self.court["closed_counts"] and self.requests == self.court["instruction_requests"]
            and self.objections == self.court["objections"].keys()
            and self.struck == {k for k, e in self.court["exams"].items() if e.get("struck")}
            and self.issued == self.court["instructions"] and self.revision == self.court["issued_revision"]
            and len(self.requests) == self.court["instruction_revision"]
            and self.answers == {k: row["answer"] for k, row in self.court["clarifications"].items()}
            and self.closed_at == self.court["closures"]
            and not any(self.callbacks.values())
        )


def verify_rulings(world, court, requests, journal):
    try:
        return RulingReview(world, court, requests, journal).verify()
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return False
