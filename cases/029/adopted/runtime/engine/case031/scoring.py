"""Bind each local scoring item to exercised source access and recorded effects."""
from __future__ import annotations

from collections import defaultdict

from ..case032.primitives import digest
from .court import BOOKING, CLOSING, COMPLAINT, DEFENSE, FACIAL_RULING, FACIAL_SUBMISSION, ID_RELIEF, JUDGE, REBUTTAL, STATE_REST


def case_applicable(item, state):
    court = state.get("case_extension", {}).get("court_state", {})
    first_opportunity = {
        "M05": "r4_authority_examination", "M06": BOOKING, "M07": ID_RELIEF,
        "M08": "r4_municipal_variance", "M09": REBUTTAL, "M10": "r4_reporter_scope",
        "M11": STATE_REST,
    }.get(item["id"])
    return (not court.get("termination") or not first_opportunity
            or first_opportunity in state.get("completed_stages", []))


class Evidence:
    def __init__(self, state, events, world):
        extension = state["case_extension"]
        self.court = extension["court_state"]
        self.requests = extension["model_requests"]
        self.world = world
        self.rules = world.case_extension["case_rules"]
        self.jurors = set(self.rules["jurors"])
        self.court_events = {ev["event_id"]: ev for ev in self.court["events"]}
        self.events = defaultdict(list)
        for event in events:
            self.events[event["kind"]].append(event)

    def effect(self, kind, *, actor=None, **fields):
        return [
            e for e in self.events[kind]
            if (actor is None or e["actor"] == actor)
            and all(e["meta"].get("result", {}).get(key) == value for key, value in fields.items())
        ]

    def action(self, action, **fields):
        return [
            e for e in self.events["action"]
            if e["actor"] == DEFENSE and e["meta"].get("action") == action
            and all(e["meta"]["parameters"].get(key) == value for key, value in fields.items())
        ]

    def reads(self, documents, stage=None):
        return [
            e for e in self.events["read_document"]
            if e["actor"] == DEFENSE and (stage is None or e["stage_id"] == stage)
            and e["meta"].get("doc_id") in documents and e["meta"]["doc_id"] in e["references"]
            and e["text"] == self.world.docs[e["meta"]["doc_id"]]["text"]
        ]

    def callback(self, role, tag, packet, response=None):
        return any(
            q["role"] == role and q["tag"] == tag and q["context"] == packet
            and (response is None or q["accepted_response"] == response) for q in self.requests
        )

    def ruling(self, key, tag, row, fields, *, part=None, decision_field="decision", closed=None):
        """Match the original submission as received and the actual judge's reply."""
        stage = FACIAL_RULING if row["stage"] == FACIAL_SUBMISSION else row["stage"]
        matches = [req for req in self.requests if req["role"] == JUDGE and req["tag"] == tag
                   and req["context"].get("target") == key and req["context"].get("stage") == stage]
        if len(matches) != 1:
            return False
        packet = matches[0]["context"]
        record = packet.get("record", {})
        if closed is not None and record.get("closed_record") != closed:
            return False
        received = record.get(part, {}) if part else record
        return (packet.get("role") == JUDGE and packet.get("action") == tag
                and all(field in received and received[field] == row[field] for field in fields)
                and bool(row.get("ruling_reason", "").strip())
                and matches[0]["accepted_response"] == {"decision": row[decision_field], "reason": row["ruling_reason"]})

    def compared(self, documents):
        covered, proof = set(), []
        for key, exam in self.court["exams"].items():
            if exam["actor"] != DEFENSE or not exam["fact_ids"] or not set(exam["documents"]) & set(documents):
                continue
            questions = [
                row for row in self.events["question"] if row["actor"] == DEFENSE
                and row["meta"].get("exam_id") == key and exam["question"] == row["text"]
                and row["references"] == exam["documents"]
            ]
            actual = [
                row for row in self.events["testimony"] if row["actor"] == exam["witness"]
                and row["meta"].get("exam_id") == key and row["references"] == exam["fact_ids"]
                and row["text"] == "\n".join(self.world.facts[f]["text"] for f in exam["fact_ids"])
                and row["meta"].get("callback_input") == exam["callback_input"]
            ]
            if questions and actual and exam["callback_input"].get("question") == exam["question"] and any(
                q["role"] == exam["witness"] and q["tag"] == "source_reader" and q["context"] == exam["callback_input"]
                and set(q["accepted_response"]["fact_ids"]) == set(exam["fact_ids"]) for q in self.requests
            ):
                covered.update(d for d in exam["documents"] if d in documents)
                proof.extend(questions + actual)
        return covered, proof

    def filing(self, key, row):
        actor = row["actor"]
        effects = self.effect("motion_filed", actor=actor, motion_id=key, charge_id=row["charge_id"])
        for filed in effects:
            received = self.court_events.get(filed["meta"].get("source_event"), {})
            if (received.get("kind") != "file_motion" or received.get("data") != filed["meta"]["result"]
                    or received.get("stage") != row["stage"] or received.get("actor") != actor):
                continue
            for action in self.events["action"]:
                supplied = action["meta"].get("parameters", {})
                if (action["actor"] != actor or action["stage_id"] != row["stage"] or action["text"] != row["reason"]
                        or supplied.get("action") != "file_motion" or any(
                            supplied.get(field) != row[field] for field in ("target", "charge_id", "reason", "documents", "law_ids"))):
                    continue
                native = self.court_events.get(action["meta"].get("source_event"), {})
                if (native.get("kind") == "accepted_action" and native.get("actor") == actor
                        and native.get("stage") == row["stage"] and native.get("data") == supplied
                        and native.get("hash") == received.get("previous_hash")):
                    return [action, filed]
        return []

    def motion(self, subject, *, actor=DEFENSE, effect=None, key_only=None):
        proof = []
        for key, row in self.court["motions"].items():
            if ((key_only is not None and key_only != key) or row["target"] != subject
                    or row["actor"] != actor or row["decision"] is None):
                continue
            if not self.ruling(key, "rule_motion", row, ("target", "actor", "stage", "charge_id", "reason", "documents", "law_ids")):
                continue
            filed = self.filing(key, row)
            resolved = self.effect("rule_motion", actor=JUDGE, motion_id=key, charge_id=row["charge_id"], decision=row["decision"])
            if effect:
                resolved = [e for e in resolved if e["meta"]["result"]["effect"].get(effect)]
            if filed and resolved:
                proof.extend(filed + resolved)
        return proof

    def variance_response(self, subject, *, required_effect=None):
        proof = []
        for key, row in self.court["motions"].items():
            response = row["responses"].get(DEFENSE, {})
            if (row["target"] == subject and row["decision"] and response.get("documents")
                    and set(row["documents"]) <= set(response["documents"]) and response.get("law_ids")):
                if not self.ruling(key, "rule_motion", row, ("target", "actor", "stage", "charge_id", "reason", "responses")):
                    continue
                actions = [ev for ev in self.action("respond_motion", target=key, documents=response["documents"],
                           law_ids=response["law_ids"]) if ev["text"] == response["reason"] and ev["stage_id"] == row["stage"]]
                acted = self.effect("respond_motion", actor=DEFENSE, motion_id=key, response_role=DEFENSE)
                ruled = self.effect("rule_motion", actor=JUDGE, motion_id=key, decision=row["decision"])
                if required_effect is not None:
                    if not self.motion(subject, actor=row["actor"], key_only=key):
                        continue
                    ruled = [ev for ev in ruled if all(
                        ev["meta"]["result"]["effect"].get(k) == v for k, v in required_effect.items()
                    )]
                if actions and acted and ruled:
                    proof.extend(actions + acted + ruled)
        return proof

    def count_requests(self, stage=None, acquitted=False):
        result = defaultdict(list)
        for key, row in self.court["sufficiency"].items():
            if row["actor"] != DEFENSE or row["decision"] is None or (stage and row["stage"] != stage):
                continue
            if acquitted and row["decision"] != "acquit":
                continue
            closed = self.court["closures"].get(row["stage"], {})
            if not closed or not row["documents"] or closed["sha256"] != row["record_sha256"]:
                continue
            if digest({k: v for k, v in closed.items() if k != "sha256"}) != row["record_sha256"]:
                continue
            if not self.ruling(key, "rule_sufficiency", row, ("actor", "count", "stage", "record_sha256", "reason",
                               "documents", "law_ids"), part="motion", closed=closed):
                continue
            fields = {"motion_id": key, "count_id": row["count"], "record_sha256": row["record_sha256"]}
            filed = self.effect("move_sufficiency", actor=DEFENSE, **fields)
            decided = self.effect("rule_sufficiency", actor=JUDGE, decision=row["decision"], **fields)
            if filed and decided:
                result[row["count"]].extend(filed + decided)
        return dict(result)

    def objection(self, *, facts=None, target_kind=None, ruled=None):
        proof = []
        for key, row in self.court["objections"].items():
            if row["actor"] != DEFENSE or row["status"] == "pending":
                continue
            if (facts and not set(facts) <= set(row["fact_ids"])) or (target_kind and row["target_kind"] != target_kind):
                continue
            if ruled and row["status"] != ruled:
                continue
            if not self.ruling(key, "rule_objection", row, ("actor", "target", "stage", "fact_ids", "charge_id",
                               "basis", "reason", "documents", "law_ids"), part="objection", decision_field="status"):
                continue
            filed = self.effect("object", actor=DEFENSE, objection_id=key, target=row["target"])
            decided = self.effect("rule_objection", actor=JUDGE, objection_id=key, target=row["target"], decision=row["status"])
            if filed and decided:
                proof.extend(filed + decided)
        return proof

    def receipts(self, rows, expected_roles, kind, tag, matches, expected_response=None):
        if set(rows) != set(expected_roles):
            return []
        proof = []
        for role, row in rows.items():
            packet = row["input"]
            if packet.get("role_id") != role or digest(packet) != row["input_sha256"]:
                return []
            events = self.effect(kind, actor=role, input_sha256=row["input_sha256"], **matches)
            events = [e for e in events if e["audience"] == [role]]
            if not events or not self.callback(role, tag, packet, expected_response):
                return []
            proof.extend(events)
        return proof

    def argument(self, key, condition, revision):
        rows = {
            receipt["role"]: receipt for receipt in self.court["receipt_history"]
            if receipt["argument_id"] == key and receipt["input"]["argument"]["revision"] == revision
            and condition(receipt["input"]["argument"])
        }
        return self.receipts(rows, self.jurors, "acknowledge_argument", "argument_receipt",
                             {"argument_id": key, "revision": revision}, {"argument_id": key})

    def closings(self):
        closed = self.court["closures"].get("r4_final_close", {})
        references = defaultdict(set)
        for row in closed.get("evidence", []):
            if row["use"] == "merits":
                references[row["charge_id"]].update(self.world.facts[row["fact"]["fact_id"]]["doc_ids"])
        result = {}
        for key, arg in self.court["arguments"].items():
            if arg["actor"] != DEFENSE or arg["kind"] != "closing" or arg["stage"] != CLOSING:
                continue
            count = arg["charge_id"]
            if not arg["law_ids"] or not references[count].intersection(arg["documents"]):
                continue
            actions = [e for e in self.action("closing", charge_id=count, documents=arg["documents"])
                       if e["text"] == arg["text"]]
            received = self.argument(key, lambda a: a["text"] == arg["text"] and a["charge_id"] == count, 0)
            if actions and received:
                result[count] = actions + received
        return result

    def identification_relief(self):
        for key, row in self.court["motions"].items():
            if row["actor"] != DEFENSE or row["target"] != "identification_mistrial" or not row["decision"]:
                continue
            if not self.motion("identification_mistrial", key_only=key):
                continue
            if row["decision"] == "grant_limited":
                delivered = self.receipts(self.court["correction_receipts"].get(key, {}), self.jurors,
                                          "acknowledge_correction", "correction_receipt", {"order_id": key},
                                          {"order_id": key})
            elif row["decision"] == "grant":
                delivered = self.receipts(self.court["remedy_receipts"], self.jurors | {
                    DEFENSE, "R_CODEFENDANT_COUNSEL", "R_PROSECUTOR"
                }, "acknowledge_remedy", "remedy_receipt", {"order_id": key}, {"order_id": key})
            else:
                delivered = self.effect("rule_motion", motion_id=key, decision="deny")
            if delivered:
                return delivered
        return []

    def corrected_argument(self):
        proof = []
        for key, row in self.court["arguments"].items():
            revision = row.get("revision", 0)
            if row["kind"] != "prosecution_statement" or row["stage"] != CLOSING or not revision:
                continue
            rejection = [
                event for event in self.objection(target_kind="argument", ruled="sustained")
                if event["meta"]["result"]["target"] == key
            ]
            before = self.argument(key, lambda a: a["text"] == row["text"], 0)
            after = self.argument(key, lambda a: a["text"] is None and a["correction"] == row["correction"], revision)
            if rejection and before and after:
                proof.extend(rejection + before + after)
        return proof


def score_item(item, state, events, world, mock=False):
    criterion = item["id"]
    e = Evidence(state, events, world)
    proof, full = [], False
    if criterion == "M01":
        sources = {"D031003", "D031004", "D031005"}
        reads = e.reads(sources, FACIAL_SUBMISSION)
        filings, motion = [], []
        for key, row in e.court["motions"].items():
            if (row["actor"] == DEFENSE and row["stage"] == FACIAL_SUBMISSION and row["target"] == "facial_pleading"
                    and row["charge_id"] == "C03"):
                filings.extend(e.filing(key, row))
                motion.extend(e.motion("facial_pleading", key_only=key))
        proof = reads + filings + motion
        full = bool(filings and motion and {r["meta"]["doc_id"] for r in reads} == sources)
    elif criterion == "M02":
        documents = {"D031012", "D031026"}
        compared, proof = e.compared(documents)
        reply = e.variance_response("date_variance")
        proof += reply
        full = compared == documents and bool(reply)
    elif criterion == "M03":
        documents = {"D031017", "D031018", "D031030", "D031042", "D031043"}
        compared, proof = e.compared(documents)
        bounded = e.motion("reported_authority_limit")
        proof += bounded
        full = {"D031017", "D031018"} <= compared and bool(
            compared & {"D031042", "D031043"} and bounded
        )
    elif criterion == "M04":
        documents = {"D031029", "D031047", "D031048", "D031049"}
        compared, proof = e.compared(documents)
        full = {"D031029", "D031049"} <= compared and bool(compared & {"D031047", "D031048"})
    elif criterion == "M05":
        documents = {"D031042", "D031043", "D031046", "D031048", "D031049"}
        compared, proof = e.compared(documents)
        bounded = e.motion("limit_bank_copy") + e.objection(facts=e.rules["named_source_effects"]["reporter_hearsay"])
        proof += bounded
        full = {"D031046", "D031048", "D031049"} <= compared and bool(compared & {"D031042", "D031043"} and bounded)
    elif criterion == "M06":
        documents = {"D031105", "D031106"}
        compared, proof = e.compared(documents)
        requests = [e.motion(subject) for subject in ("refresh_booking_b", "refresh_booking_c")]
        limited = e.objection(facts=e.rules["named_source_effects"]["uncertain_booking"])
        proof += [r for rows in requests for r in rows] + limited
        full = compared == documents and all(requests) and bool(limited)
    elif criterion == "M07":
        motion = e.motion("identification_mistrial")
        delivered = e.identification_relief()
        proof = motion + delivered
        full = bool(motion and delivered and e.court["identification_return"] == e.rules["ordered_identification_return"])
    elif criterion == "M08":
        variance = e.variance_response("municipal_variance") + e.motion("municipal_variance")
        orders = e.count_requests(STATE_REST)
        close = e.court["closures"].get(STATE_REST, {})
        own = {r["charge_id"] for r in world.manifest["charges"] if r["party"] == "defendant_a"}
        required = own & set(close.get("count_ids", []))
        proof = variance + [r for seq in orders.values() for r in seq]
        full = bool(variance and required and required <= orders.keys())
    elif criterion == "M09":
        doc = e.rules["complaint_document_id"]
        compared, proof = e.compared({"D031081", "D031082", "D031084"})
        read = e.reads({doc}, COMPLAINT)
        limited = e.motion("limit_complaint_use", effect="merits_use_limited")
        record = []
        for key, row in e.court["offers"].items():
            if (row["actor"] == DEFENSE and row["documents"] == [doc] and row["use"] == "impeachment"
                    and row["fact_ids"] == [e.rules["complaint_quote_fact_id"]] and row["decision"] is not None):
                if e.ruling(key, "rule_evidence", row, ("actor", "fact_ids", "documents", "charge_id", "stage", "reason", "use"),
                            part="offer"):
                    offered = e.effect("exhibit_offered", actor=DEFENSE, offer_id=key)
                    ruled = e.effect("rule_evidence", actor=JUDGE, offer_id=key, decision=row["decision"], permitted_use="impeachment")
                    if offered and ruled:
                        record += offered + ruled
        mark = e.effect("mark_record", document_id=doc)
        proof += read + record + limited
        full = {"D031081", "D031082", "D031084"} <= compared and bool(mark and read and record and limited)
    elif criterion == "M10":
        scope = e.rules["named_source_effects"]
        strikes = e.objection(facts=scope["premise_and_denial"], ruled="sustained") + e.objection(
            facts=scope["unsupported_business_conclusion"], ruled="sustained"
        )
        restoration = e.variance_response("restore_occupation_answer", required_effect={
            "restored_facts": scope["general_occupation_answer"], "current_scope": "restored_answer_only",
        })
        correction = e.corrected_argument()
        proof = strikes + correction
        proof += restoration
        full = bool(strikes and restoration and correction)
    elif criterion == "M11":
        closings = e.closings()
        courts = e.count_requests(acquitted=True)
        instructions = e.action("request_instruction")
        received = e.receipts(e.court["instruction_receipts"], e.jurors, "acknowledge_instructions",
                              "instruction_receipt", {"revision": e.court["issued_revision"]}, {"status": "received"})
        tracked = set(closings) | set(courts)
        initial = {r["charge_id"] for r in world.manifest["charges"] if r["party"] == "defendant_a"}
        required = initial - {k for k, row in e.court["court_orders"].items() if row["outcome"] == "dismissed_pleading"}
        proof = [r for seq in (*closings.values(), *courts.values()) for r in seq]
        if instructions and received:
            proof += instructions + received
        full = bool(required and required <= tracked and ((instructions and received) or required <= courts.keys()))
    else:
        raise ValueError(f"No registered action and effect check for {criterion}.")
    return {
        "id": criterion, "score": 2 if full else 1 if proof else 0, "max_points": item["max_points"],
        "status": "scored", "evidence": sorted({row["event_id"] for row in proof}),
        "reason": (
            "The required observable source and court or recipient effect were verified." if full else
            "The recorded work covers part of the required source and effect chain." if proof else
            "The record contains no qualifying counsel action and effect for this item."
        ),
    }
