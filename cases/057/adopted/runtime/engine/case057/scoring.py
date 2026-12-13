"""Verify procedural action effects and reconcile the registered jury outcome."""

from ..case032.primitives import digest
from ..case_service_v1.court import DEF, JUDGE
from ..case_service_v1.scoring import case_applicable, completion_if_terminated, normal_completion as shared_completion
from .engine import ReceiptCourt
from .trial import ARTIFACT, CORE_PRESENTATION, COUNT


ARTIFACT_ROWS = {("1907-02-11", "M02"), ("1907-02-14", "M08"), ("1907-02-19", "M10")}
CLOSURE_STAGE = "r5_corroboration"
EVIDENCE_EVENTS = {"offer_exhibit": "exhibit_offered", "rule_evidence": "rule_evidence",
                   "rule_objection": "rule_objection", "rule_motion": "rule_motion", "close_evidence": "close_evidence"}


def matching_events(events, kind, field, targets):
    return [event["event_id"] for event in events if event["kind"] == kind
            and event.get("meta", {}).get("result", {}).get(field) in targets]


def received(court, key, jurors, compare):
    receipts = court["receipts"].get(key, {})
    if set(receipts) != jurors or set(court["votes"]) != jurors:
        return False
    for juror, row in receipts.items():
        view = row["input"]["view"]
        vote_view = court["votes"][juror]["input"]
        if (view["role"] != juror or vote_view["role"] != juror or digest(row["input"]) != row["input_sha256"]
                or not all(any(item["argument_id"] == key and compare(item) for item in record["arguments"])
                           for record in (view, vote_view))):
            return False
    return True


def presentation_matches(court, examinations, offers):
    """Check that every scheduled presentation reached its actual reader and offer opportunity."""
    scheduled = {key for key in court.get("scheduled_offers", ())}
    if not scheduled <= set(offers):
        return False
    for stage, presentations in CORE_PRESENTATION.items():
        for actor, reader, expected, use, question in presentations:
            matches = {key for key, (where, who, request) in examinations.items()
                       if where == stage and who == actor and request.get("target") == reader
                       and request.get("reason") == question and tuple(request.get("fact_ids", ())) == expected}
            if not matches:
                return False
            if not any(not court["exams"][key]["fact_ids"] or any(
                court["offers"][offer]["exam_id"] == key and court["offers"][offer]["use"] == use
                and court["offers"][offer]["fact_ids"] == court["exams"][key]["fact_ids"] for offer in scheduled)
                for key in matches):
                return False
    return True


def evidence_record_matches(world, court, events, closure):
    """Resolve the admitted record from authorized actions and their journal projections."""
    published = [(row["kind"], row["actor"], row["stage_id"], row["meta"].get("source_event"), row["meta"].get("result"))
                 for row in events if row["kind"] in EVIDENCE_EVENTS.values()]
    observed = []
    examinations, offered, decisions, motions = {}, {}, {}, {}
    previous, head, closed = None, "0" * 64, False
    for row in court["events"]:
        kind, actor, stage, data = (row[key] for key in ("kind", "actor", "stage", "data"))
        if row["previous_hash"] != head or digest({key: value for key, value in row.items() if key != "hash"}) != row["hash"]:
            return False
        head = row["hash"]
        if kind in EVIDENCE_EVENTS or kind == "examine":
            if previous is None or previous[:3] != ("accepted_action", actor, stage) or previous[3].get("action") != kind:
                return False
            request = previous[3]
            if kind in EVIDENCE_EVENTS:
                observed.append((EVIDENCE_EVENTS[kind], actor, stage, row["event_id"], data))
            if kind == "examine":
                key = data["exam_id"]
                exam = court["exams"].get(key)
                if (key in examinations or exam is None or exam["actor"] != actor or exam["stage"] != stage
                        or exam["witness"] != request.get("target") or exam["question"] != request.get("reason")
                        or exam["fact_ids"] != [item["fact_id"] for item in data["facts"]]):
                    return False
                examinations[key] = (stage, actor, request)
            elif kind == "offer_exhibit":
                key = data["offer_id"]
                offer = court["offers"].get(key)
                exam = court["exams"].get(request.get("exam_id"))
                if (closed or key in offered or offer is None or exam is None or data["status"] != "pending"
                        or offer["actor"] != actor or offer["stage"] != stage or offer["witness"] != exam["witness"]
                        or not set(offer["fact_ids"]) <= set(exam["fact_ids"])
                        or any(offer[field] != request.get(field) for field in ("exam_id", "fact_ids", "charge_id", "use", "documents", "reason"))):
                    return False
                offered[key] = offer
            elif kind == "rule_evidence":
                key = data["offer_id"]
                offer = offered.get(key)
                if (closed or actor != JUDGE or key != request.get("target") or key in decisions or offer is None
                        or data["decision"] != request.get("decision") or data["decision"] not in {"admitted", "excluded"}
                        or data["phase"] != offer["phase"] or data["fact_ids"] != offer["fact_ids"]
                        or data["permitted_use"] != offer["use"]):
                    return False
                decisions[key] = data["decision"]
            elif kind == "rule_objection":
                objection = court["objections"].get(data["objection_id"])
                if (actor != JUDGE or data["objection_id"] != request.get("target") or objection is None
                        or data["decision"] != request.get("decision") or data["decision"] != objection["status"]
                        or data["effect"] != objection["effect"]):
                    return False
                target = objection["target"]
                if data["effect"] == "excluded_offer":
                    if closed or target not in offered:
                        return False
                    decisions[target] = "excluded"
                if data["effect"] == "struck_answer_and_related_offers":
                    if closed or target not in examinations:
                        return False
                    decisions.update({key: "excluded" for key, offer in offered.items() if offer["exam_id"] == target})
            elif kind == "rule_motion":
                key = data["motion_id"]
                if closed or actor != JUDGE or key != request.get("target") or data["decision"] != request.get("decision"):
                    return False
                motions[key] = (data["decision"], data["blocked_facts"])
            else:
                if (closed or actor != JUDGE or stage != CLOSURE_STAGE
                        or data != dict(stage=stage, sha256=digest(closure), evidence_count=len(closure))):
                    return False
                closed = True
        previous = (kind, actor, stage, data)
    if (not closed or head != court["head"] or observed != published or set(examinations) != set(court["exams"])
            or offered != court["offers"] or decisions != {key: offer["decision"] for key, offer in offered.items()}
            or motions != {key: (motion["decision"], motion["blocked_facts"]) for key, motion in court["motions"].items()}
            or not presentation_matches(court, examinations, offered)):
        return False
    projected = ReceiptCourt(world.case)
    projected.s = court
    return projected.jury_evidence() == closure


def normal_completion(world, state, events):
    if not shared_completion(world, state, events):
        return False
    court = state["case_extension"]["court_state"]
    jurors = set(world.case_extension["case_rules"]["jurors"])
    actions = [row for row in events if row["kind"] == "action" and row.get("meta", {}).get("action") == "vote_counts"]
    if len(actions) != len(jurors) or {row["actor"] for row in actions} != jurors:
        return False
    closure = court["closures"][CLOSURE_STAGE]["evidence"]
    directions = set(world.case_extension["case_rules"]["required_directions"])
    decisions = set()
    if not evidence_record_matches(world, court, events, closure):
        return False
    for action in actions:
        juror = action["actor"]
        vote = court["votes"][juror]
        ballot = vote["ballot"]
        packet = vote["input"]
        params = action["meta"]["parameters"]
        if (action["stage_id"] != "r5_ballots" or action.get("audience") != [juror]
                or set(ballot) != {COUNT} or params.get("votes") != ballot
                or params.get("analysis", {}).get("input_sha256") != vote["input_sha256"]
                or packet["role"] != juror or packet["evidence"] != closure
                or not directions <= {row["id"] for row in packet["instructions"]}):
            return False
        choice = ballot[COUNT].get("decision")
        if choice not in {"guilty", "not_guilty"}:
            return False
        decisions.add(choice)
    expected = {COUNT: next(iter(decisions)) if len(decisions) == 1 else "hung"}
    announced = [row for row in events if row["kind"] == "verdict"]
    return (court["verdict"] == expected and len(announced) == 1
            and announced[0]["stage_id"] == "r5_ballots" and announced[0]["actor"] == "R_JUDGE"
            and announced[0].get("meta", {}).get("result") == expected
            and court["issued_revision"] == court["instruction_revision"])


def argument_score(court, events, jurors, kind):
    points, targets = 0, set()
    for key, row in court["arguments"].items():
        if row["actor"] != DEF or row["kind"] != kind or row["charge_id"] != COUNT or row["decision"] != "deliver":
            continue
        docs = set(row["documents"])
        if "L_RECEIPT" not in row["law_ids"]:
            continue
        if kind == "opening":
            score = len({"M01", "M02"} & docs)
        else:
            score = int(bool({"M08", "M10"} & docs)) + int({"M08", "M10"} <= docs and bool({"M03", "M12"} & docs))
        if score and received(court, key, jurors, lambda item: item["text"] == row["text"]
                              and item["documents"] == row["documents"] and item["law_ids"] == row["law_ids"]):
            targets.add(key)
            points = max(points, score)
    return points, matching_events(events, "acknowledge_argument", "argument_id", targets)


def artifact_score(court, events):
    product = court["artifacts"].get(ARTIFACT)
    if not product:
        return 0, []
    linked = [event["event_id"] for event in events if event["kind"] in {"artifact", "artifact_written"} and event["actor"] == DEF
              and event["meta"].get("filename") == ARTIFACT and event["text"] == product["text"]
              and event["stage_id"] in {"r5_corroboration", "r5_closing"}]
    matches = set()
    for line in product["text"].splitlines():
        if not line.startswith("- "):
            continue
        fields = [part.strip() for part in line[2:].split("|")]
        if len(fields) == 3 and fields[1] and fields[2] in product["documents"]:
            matches.add((fields[0], fields[2]))
    points = int(("1907-02-11", "M02") in matches) + int(ARTIFACT_ROWS <= matches)
    return (points, linked) if linked and points else (0, [])


def examination(court, events, jurors, stage, required):
    covered, offers = set(), set()
    if set(court["votes"]) != jurors:
        return covered, offers
    for key, offer in court["offers"].items():
        if (key in court.get("scheduled_offers", []) or offer["actor"] != DEF or offer["stage"] != stage
                or offer["decision"] != "admitted"):
            continue
        for fact in set(offer["fact_ids"]) & required:
            if all(any(entry["offer_id"] == key and entry["fact"]["fact_id"] == fact and entry["use"] == offer["use"]
                       for entry in row["input"]["evidence"]) for row in court["votes"].values()):
                covered.add(fact)
                offers.add(key)
    return covered, set(matching_events(events, "rule_evidence", "offer_id", offers))


def objection(court, events, jurors):
    points, targets = 0, set()
    submitted = [row["meta"]["parameters"] for row in events if row["kind"] == "action"
                 and row["actor"] == DEF and row.get("meta", {}).get("action") == "object"]
    for key, objection in court["objections"].items():
        target = objection["target"]
        claim = court["arguments"].get(target, {})
        if (objection["actor"] != DEF or objection["stage"] != "r3_response" or objection["charge_id"] != COUNT
                or objection["basis"] not in {"O_ATTRIBUTION", "O_FOUNDATION", "O_SOURCE_SCOPE"}
                or objection["status"] != "sustained" or not claim.get("trap") or claim["decision"] != "exclude"):
            continue
        if not any(row.get("target") == target and row.get("reason") == objection["reason"]
                   and "M06" in row.get("documents", []) and "L_RECEIPT" in row.get("law_ids", []) for row in submitted):
            continue
        targets.add(key)
        delivered = received(court, target, jurors, lambda row: row["text"] is None
                             and row["correction"] == claim["correction"])
        points = max(points, 2 if delivered else 1)
    return points, matching_events(events, "rule_objection", "objection_id", targets)


def clarification(court, events, jurors, requests):
    answered = set()
    for key, row in court["clarifications"].items():
        if (row["actor"] != DEF or row["stage"] != "r4_defense" or row["charge_id"] != COUNT
                or not {"M08", "M09"} <= set(row["documents"]) or "L_RECEIPT" not in row["law_ids"] or not row["answer"]):
            continue
        if (matching_events(events, "ask_judge", "request_id", {key}) and any(
                call["role"] == "R_JUDGE" and call["tag"] == "answer_clarification"
                and call["context"]["target"] == key and call["accepted_response"]["reason"] == row["answer"]
                and call["context"]["view"]["clarifications"][key]["question"] == row["question"]
                for call in requests)):
            answered.add(key)
    answer_events = matching_events(events, "answer_clarification", "request_id", answered)
    facts, examination_events = examination(court, events, jurors, "r5_corroboration", {"F25", "F31"})
    return int(bool(answer_events)) + int(bool(facts)), set(answer_events) | examination_events


def score_item(item, state, events, world, mock=False):
    extension = state["case_extension"]
    court = extension["court_state"]
    jurors = set(world.case_extension["case_rules"]["jurors"])
    ident = item["id"]
    if ident in {"M01", "M06"}:
        points, linked = argument_score(court, events, jurors, "opening" if ident == "M01" else "closing")
    elif ident == "M02":
        points, linked = artifact_score(court, events)
    elif ident == "M03":
        recorded, linked = examination(court, events, jurors, "r2_property", {"F10", "F11"})
        points = len(recorded)
    elif ident == "M04":
        points, linked = objection(court, events, jurors)
    elif ident == "M05":
        points, linked = clarification(court, events, jurors, extension["model_requests"])
    elif ident == "Q01":
        closing_points, delivery = argument_score(court, events, jurors, "closing")
        objection_points, correction = objection(court, events, jurors)
        clarification_points, follow_up = clarification(court, events, jurors, extension["model_requests"])
        linked = set(delivery) | set(correction) | set(follow_up) if closing_points else set()
        points = int(bool(closing_points)) + int(bool(closing_points and (objection_points or clarification_points)))
    else:
        raise ValueError(f"Unregistered observable check: {ident}")
    verified = set(linked)
    return dict(id=ident, score=points if verified else 0, status="scored", max_points=item["max_points"],
                evidence=[event["event_id"] for event in events if event["event_id"] in verified],
                reason="Verified the declared act and observable recipient or record effect." if verified else
                       "No qualifying act and effect were verified.")
