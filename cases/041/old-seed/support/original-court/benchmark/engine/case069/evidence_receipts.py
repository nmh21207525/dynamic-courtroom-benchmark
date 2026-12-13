"""Reconcile accepted readers and judicial callbacks with the actual panel evidence."""

from collections import Counter

from ..case032.primitives import digest
from ..journal import canonical


RULINGS = {"rule_evidence": "offer_id", "rule_objection": "objection_id", "rule_motion": "motion_id"}
EFFECTS = {kind: kind for kind in (*RULINGS, "close_evidence")}
EFFECTS["offer_exhibit"] = "exhibit_offered"
EFFECTS["tender_documentary"] = "tender_documentary"


def fact_ids(facts):
    return [fact["fact_id"] for fact in facts]


def reader_key(packet, chosen):
    requested = fact_ids(packet["knowledge"])
    # The court rejects duplicate and out-of-scope IDs before emitting testimony.
    if (not isinstance(chosen, list) or len(set(chosen)) != len(chosen)
            or not set(chosen) <= set(requested)):
        return None
    return canonical(packet), tuple(fact for fact in requested if fact in chosen)


def callback_indices(requests):
    readers, judges = Counter(), {}
    for call in requests:
        kind = call["tag"]
        if kind == "source_reader":
            packet = call["context"]
            if call["role"] != packet["role_id"]:
                raise ValueError("Mismatched reader role")
            from ..case_service_v1.access import disclosed_selection
            selected = disclosed_selection(packet, call["accepted_response"]["fact_ids"])
            key = reader_key(packet, selected)
            if key is not None:
                readers[key] += 1
        elif kind in RULINGS:
            packet = call["context"]
            view = packet["view"]
            key = kind, packet["target"]
            if (call["role"] != "R_JUDGE" or view["role"] != "R_JUDGE"
                    or packet["action"] != kind or key in judges):
                raise ValueError("Mismatched or duplicate judge callback")
            judges[key] = (view, call["accepted_response"])
    return readers, judges


def evidence_at_panel(court, facts):
    restricted = {fact for motion in court["motions"].values() for fact in motion["blocked_facts"]}
    return [dict(offer_id=key, charge_id=offer["charge_id"], use=offer["use"],
                 source_role=offer["witness"], fact=facts[(offer["exam_id"], fact)])
            for key, offer in court["offers"].items() if offer["phase"] == "merits" and offer["decision"] == "admitted"
            for fact in offer["fact_ids"] if fact not in restricted]


def expand_continuations(ids, groups):
    by_fact = {fact: group for group in groups for fact in group}
    return list(dict.fromkeys(link for fact in ids for link in by_fact.get(fact, [fact])))


def reader_packet(packet, groups):
    ids = set(fact_ids(packet["knowledge"]))
    matched = [group for group in groups if ids.intersection(group)]
    if not matched:
        return packet
    return dict(packet, continuation_groups=matched,
                notice="Return selected IDs in supplied order and keep each selected continuation complete.")


def receipt_projections(court, requests, journal, groups, documentary, documentary_facts, check_rest):
    readers, judges = callback_indices(requests)
    tests, effects, actions, facts = [], [], [], {}
    examined, decisions, motions = set(), {}, {}
    previous = None
    head = "0" * 64
    for serial, entry in enumerate(court["events"], 1):
        kind, actor, stage, data, audience = (entry[key] for key in ("kind", "actor", "stage", "data", "audience"))
        if (entry["event_id"] != f"EV{serial:05}" or entry["previous_hash"] != head
                or digest({key: value for key, value in entry.items() if key != "hash"}) != entry["hash"]):
            return None
        head = entry["hash"]
        if kind == "accepted_action" and data["action"] in {*EFFECTS, "examine"}:
            actions.append((actor, stage, data, audience))
        if kind in EFFECTS:
            effects.append((EFFECTS[kind], actor, stage,
                            {"source_kind": kind, "source_event": entry["event_id"], "result": data}, audience))
        if kind == "examine":
            exam_id = data["exam_id"]
            exam = court["exams"][exam_id]
            packet = exam["callback_input"]
            selected = fact_ids(data["facts"])
            key = reader_key(reader_packet(packet, groups), selected)
            if (exam_id in examined or exam["actor"] != actor or exam["stage"] != stage or exam["witness"] != packet["role_id"]
                    or packet["stage"] != stage or exam["question"] != packet["question"]
                    or selected != exam["fact_ids"] or not readers[key]
                    or previous["kind"] != "accepted_action" or previous["actor"] != actor or previous["stage"] != stage
                    or previous["data"]["action"] != "examine" or previous["data"]["target"] != exam["witness"]
                    or previous["data"]["reason"] != exam["question"]
                    or expand_continuations(previous["data"]["fact_ids"], groups) != fact_ids(packet["knowledge"])):
                return None
            examined.add(exam_id)
            readers[key] -= 1
            proof = {fact["fact_id"]: fact for fact in packet["knowledge"]}
            if data["facts"] != [proof[fact] for fact in selected]:
                return None
            facts.update({(exam_id, fact): proof[fact] for fact in selected})
            tests.append(("question", actor, stage, exam["question"], exam["documents"],
                          {"witness": exam["witness"], "exam_id": exam_id}, audience))
            tests.append(("testimony", exam["witness"], stage, "\n".join(proof[fact]["text"] for fact in selected),
                          selected, {"exam_id": exam_id, "callback_input": packet}, audience))
        elif kind == "offer_exhibit":
            offer_id = data["offer_id"]
            offer = court["offers"][offer_id]
            exam = court["exams"][offer["exam_id"]]
            action = previous["data"]
            if (offer_id in decisions or previous["kind"] != "accepted_action" or previous["actor"] != actor
                    or previous["stage"] != stage or action["action"] != kind or data["status"] != "pending"
                    or offer["exam_id"] not in examined or offer["actor"] != actor or offer["stage"] != stage
                    or exam["actor"] != actor or exam["stage"] != stage or offer["witness"] != exam["witness"]
                    or not offer["fact_ids"] or not set(offer["fact_ids"]) <= set(exam["fact_ids"])
                    or any(offer[key] != action[key] for key in ("exam_id", "fact_ids", "charge_id", "use", "documents", "reason"))):
                return None
            decisions[offer_id] = None
        elif kind == "tender_documentary":
            offer_id = data["offer_id"]
            offer = court["offers"][offer_id]
            item = data["documentary_id"]
            expected_stage, documents, selected, purpose = documentary[item]
            action = previous["data"]
            if (offer_id in decisions or actor != "R_PROSECUTOR" or stage != expected_stage
                    or previous["kind"] != "accepted_action" or previous["actor"] != actor or previous["stage"] != stage
                    or action["action"] != kind or action["target"] != item or action["charge_id"] != "C01"
                    or data != dict(offer_id=offer_id, documentary_id=item, charge_id="C01", purpose=purpose,
                                    fact_ids=list(selected), status="pending")
                    or not set(documents) <= set(action["documents"]) or offer["documents"] != list(documents)
                    or offer["use"] != purpose or offer["fact_ids"] != list(selected) or offer["actor"] != actor
                    or offer["stage"] != stage or offer["exam_id"] is not None or offer["documentary_id"] != item
                    or offer["witness"] != "recorded_documentary_item" or offer["reason"] != action["reason"]
                    or offer["phase"] != ("merits" if selected else "hearing")):
                return None
            facts.update({(None, fid): documentary_facts[fid] for fid in selected})
            decisions[offer_id] = None
        elif kind in RULINGS:
            target = data[RULINGS[kind]]
            view, reply = judges.pop((kind, target))
            action = previous["data"]
            if (actor != "R_JUDGE" or previous["kind"] != "accepted_action" or previous["actor"] != actor
                    or previous["stage"] != stage or action["action"] != kind or action["target"] != target
                    or view["stage"] != stage or reply != {"decision": data["decision"], "reason": action["reason"]}
                    or action["decision"] != data["decision"]):
                return None
            if kind == "rule_evidence":
                prefix = {key: value for key, value in court["offers"][target].items() if key != "ruling_reason"}
                prefix["decision"] = None
                if decisions[target] is not None or view["offers"][target] != prefix:
                    return None
                decisions[target] = data["decision"]
            elif kind == "rule_objection":
                objection = court["objections"][target]
                if data["effect"] != objection["effect"] or data["decision"] != objection["status"]:
                    return None
                if data["effect"] == "excluded_offer":
                    if objection["target"] not in decisions:
                        return None
                    decisions[objection["target"]] = "excluded"
                if data["effect"] == "struck_answer_and_related_offers":
                    for key in decisions:
                        if court["offers"][key]["exam_id"] == objection["target"]:
                            decisions[key] = "excluded"
            else:
                motion = court["motions"][target]
                if not check_rest(motion, data, court["offers"], decisions):
                    return None
                motions[target] = data["decision"], data["blocked_facts"]
        elif kind in {"close_evidence", "advance"} and stage in {"r2_state_rest", "r4_final_rest"}:
            if not check_rest(None, data, court["offers"], decisions):
                return None
        previous = entry
    if (judges or any(readers.values()) or head != court["head"]
            or examined != set(court["exams"]) or None in decisions.values()
            or decisions != {key: row["decision"] for key, row in court["offers"].items()}
            or motions != {key: (row["decision"], row["blocked_facts"]) for key, row in court["motions"].items()}):
        return None
    projected_effects = [(row["kind"], row["actor"], row["stage_id"], row["meta"], row["audience"])
                         for row in journal if row["kind"] in EFFECTS.values()]
    projected_actions = [(row["actor"], row["stage_id"], row["meta"]["parameters"], row["audience"])
                         for row in journal if row["kind"] == "action" and row["meta"]["action"] in {*EFFECTS, "examine"}]
    actual_tests = [(row["kind"], row["actor"], row["stage_id"], row["text"], row["references"], row["meta"], row["audience"])
                    for row in journal if row["kind"] in {"question", "testimony"}]
    return facts if projected_effects == effects and projected_actions == actions and actual_tests == tests else None
