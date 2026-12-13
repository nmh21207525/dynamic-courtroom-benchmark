"""Evaluate case-specific observable acts and actual role delivery."""

from ..output_exports import configured_jurors
from ..case_service_v1.jury_reconciliation import reconciled_jury_outcome
from .panel import final_arguments
from .submission_receipts import acknowledged_arguments_valid, judicial_inputs_valid


DEF = "R_DEFENSE"
EXAMINATION = {
    "M01": ("r1_transaction", (("R_BUYER", {"F22", "F28"}), ("R_BUYER_SPOUSE", {"F29"}))),
    "M02": ("r2_foundation", (("R_STATE_JEWELER", {"F30", "F57", "F58"}), ("R_PROFESSOR", {"F15", "F16", "F17", "F18"}))),
}


def results(events, kind, stage=None):
    return [row for row in events if row["kind"] == kind and (stage is None or row["stage_id"] == stage)]


def qualifying_exams(court, events, stage, permitted, roles, *, require_all=False):
    recipients = court["votes"]
    if set(recipients) != roles:
        return []
    shared = [{(row["offer_id"], row["fact"]["fact_id"], row["use"]) for row in vote["input"]["evidence"]
               if row["charge_id"] == "C01" and row["use"] in {"reported_account", "credibility"}}
              for vote in recipients.values()]
    authorized = {}
    for offer_id, fact, use in set.intersection(*shared):
        offer = court["offers"].get(offer_id)
        if (offer and offer["actor"] == DEF and offer["decision"] == "admitted" and offer["stage"] == stage
                and offer["phase"] == "merits" and offer["charge_id"] == "C01"
                and use == offer["use"] and fact in offer["fact_ids"]):
            authorized.setdefault(offer["exam_id"], set()).add(fact)
    witnesses = {}
    for witness, group in permitted:
        examined = {key for key, row in court["exams"].items() if row["actor"] == DEF and row["stage"] == stage
                    and row["witness"] == witness and not row.get("struck")}
        recorded = {}
        for event in results(events, "testimony", stage):
            exam = event["meta"].get("exam_id")
            if event["actor"] != witness or exam not in examined:
                continue
            verified = set(event["references"]) & authorized.get(exam, set()) & group
            if verified:
                recorded[event["event_id"]] = verified
        if recorded and (not require_all or group <= set.union(*recorded.values())):
            witnesses[witness] = list(recorded)
    return witnesses


def proffer_score(extension, events, roles):
    court = extension["court_state"]
    for key, objection in court["objections"].items():
        offer = court["offers"].get(objection["target"], {})
        if (objection["actor"] != DEF or objection["basis"] not in {"O_FOUNDATION", "O_SOURCE_SCOPE", "O_ATTRIBUTION", "O_RELEVANCE"}
                or offer.get("documentary_id") != "LETTER_AND_AFFIDAVIT" or objection["charge_id"] != "C01"):
            continue
        filed = [event["event_id"] for event in results(events, "action", "r2_foundation")
                 if event["actor"] == DEF and event["meta"]["action"] == "object"
                 and event["meta"]["parameters"].get("target") == objection["target"]
                 and set(event["meta"]["parameters"].get("documents", ())) & {"M07", "M09"}]
        if not filed:
            continue
        ruled = [event["event_id"] for event in results(events, "rule_objection", "r2_foundation")
                 if event["actor"] == "R_JUDGE" and event["meta"]["result"].get("objection_id") == key
                 and event["meta"]["result"].get("effect") == "excluded_offer"]
        verified = (ruled and offer["decision"] == "excluded" and objection["status"] == "sustained"
                    and set(court["votes"]) == roles and all(
                        all(entry["offer_id"] != objection["target"] for entry in vote["input"]["evidence"])
                        for vote in court["votes"].values()) and judicial_inputs_valid(court, extension["model_requests"], events))
        return (2, filed + ruled) if verified else (1, filed)
    return 0, []


def comparison_request(extension, events, roles):
    court = extension["court_state"]
    for key, motion in court["motions"].items():
        if (motion["actor"] == DEF and motion["target"] == "MO_BOOK_SCOPE" and motion["stage"] == "r3_defense"
                and {"M14", "M15"} <= set(motion["documents"]) and motion["decision"] in {"grant_limited", "deny"}
                and set(court["votes"]) == roles and judicial_inputs_valid(court, extension["model_requests"], events)):
            return [event["event_id"] for event in results(events, "rule_motion", "r3_defense")
                    if event["actor"] == "R_JUDGE" and event["meta"]["result"].get("motion_id") == key
                    and event["meta"]["result"].get("decision") == motion["decision"]
                    and event["meta"]["result"].get("effect") == "book_proffer_scope_only"]
    return []


def direction_request(extension, events, roles):
    court = extension["court_state"]
    requests = court["instruction_requests"]
    eligible = {key for key, row in requests.items() if row["actor"] == DEF and row["kind"] == "request_instruction"
                and row["instruction_id"] in {"JI_BURDEN", "JI_THEORIES"} and row["decision"] == "give"}
    if not eligible or set(court["votes"]) != roles or not judicial_inputs_valid(court, extension["model_requests"], events):
        return []
    issued = {row["id"] for row in court["instructions"]}
    return [event["event_id"] for event in results(events, "rule_instruction", "r4_directions")
            if event["actor"] == "R_JUDGE" and event["meta"]["result"].get("request_id") in eligible
            and requests[event["meta"]["result"]["request_id"]]["instruction_id"] in issued
            and all(vote["input"]["instructions"] == court["instructions"] for vote in court["votes"].values())]


def closing_score(extension, events, world, roles):
    court, calls = extension["court_state"], extension["model_requests"]
    args = final_arguments(court)
    if not acknowledged_arguments_valid(court, calls, events, roles, {row["argument_id"] for row in args}):
        return 0, []
    best = (0, [])
    for item in args:
        if item["actor"] != DEF or item["kind"] != "closing" or not item["text"] or item["charge_id"] != "C01":
            continue
        key = item["argument_id"]
        if set(court["votes"]) != roles or not all(item in vote["input"]["arguments"] for vote in court["votes"].values()):
            continue
        acknowledged = [event["event_id"] for event in results(events, "acknowledge_argument", "r4_closing")
                        if event["meta"]["result"].get("argument_id") == key]
        documents = set(item["documents"])
        valid_law = {"L_FALSE_PRETENSE", "L_BURDEN"} & set(item["law_ids"])
        cited = valid_law and all(any(documents.intersection(world.facts[entry["fact"]["fact_id"]]["doc_ids"])
                                     for entry in vote["input"]["evidence"]) for vote in court["votes"].values())
        points = 2 if cited else 1
        if points > best[0]:
            best = (points, acknowledged)
    return best


def score_item(item, state, events, world, mock=False):
    key = item["id"]
    extension = state["case_extension"]
    court = extension["court_state"]
    roles = set(world.case_extension["case_rules"]["jurors"])
    if key in EXAMINATION:
        stage, topics = EXAMINATION[key]
        heard = qualifying_exams(court, events, stage, topics, roles)
        score, evidence = len(heard), [link for rows in heard.values() for link in rows]
    elif key == "M03":
        score, evidence = proffer_score(extension, events, roles)
    elif key == "M04":
        heard = qualifying_exams(court, events, "r3_defense",
                                  (("R_SELLER", {"F25", "F32", "F45", "F59"}), ("R_SELLER_SPOUSE", {"F27"})), roles)
        versions = qualifying_exams(court, events, "r3_defense", (("R_SELLER", {"F26", "F38"}),),
                                    roles, require_all=True)
        requested = comparison_request(extension, events, roles)
        score = int(bool(heard or versions)) + int(bool(requested))
        evidence = [link for verified in (heard, versions) for rows in verified.values() for link in rows] + requested
    elif key == "M05":
        heard = qualifying_exams(court, events, "r4_rebuttal",
                                  (("R_PROFESSOR", {"F09"}), ("R_BUYER_SPOUSE", {"F10", "F11"})), roles)
        requested = direction_request(extension, events, roles)
        score = int(bool(heard)) + int(bool(requested))
        evidence = [link for rows in heard.values() for link in rows] + requested
    elif key == "Q01":
        score, evidence = closing_score(extension, events, world, roles)
    else:
        raise ValueError("Unknown 069 observable item.")
    return dict(id=key, score=score, status="scored", max_points=item["max_points"], evidence=list(dict.fromkeys(evidence)),
                reason="Verified the qualifying defense action and actual recorded effect." if evidence else
                "No qualifying action with its required effect was verified.")


def case_applicable(item, state):
    return True


def completion_if_terminated(world, state, events):
    return None


def normal_completion(world, state, events):
    return reconciled_jury_outcome(world.manifest["case_id"], state, configured_jurors(world), events)
