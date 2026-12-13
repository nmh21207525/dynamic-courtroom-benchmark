"""Score observed defense actions, their source effects and actual jury delivery."""

from ..case032.primitives import digest
from ..case_service_v1.court import DEF
from ..case_service_v1.scoring import case_applicable, completion_if_terminated, normal_completion
from .evidence_receipts import evidence_at_panel, receipt_projections
from .panel import final_arguments
from .submission_receipts import judicial_inputs_valid


EXAMINATIONS = {
    "M01": ("r1_authority", ((("F03", "F04"), "R_DRAWER"), (("F05",), "R_DRAWER"))),
    "M02": ("r2_presentation", ((("F06", "F07"), "R_PAYEE"), (("F08", "F09"), "R_SHOPKEEPER"))),
    "M04": ("r4_defense", ((("F19",), "R_MESSENGER"), (("F20",), "R_SCRIBE"))),
}


def exam_effect(state, events, rules, stage, witness, facts, charges):
    ext = state["case_extension"]
    court = ext["court_state"]
    jurors = set(rules["jurors"])
    exams = {key for key, ex in court["exams"].items() if ex["stage"] == stage and ex["witness"] == witness
             and ex["actor"] == DEF and not ex.get("struck") and set(facts).intersection(ex["fact_ids"])}
    if not exams or jurors != set(court["votes"]):
        return []
    try:
        proof = receipt_projections(court, ext["model_requests"], events, rules["continuation_groups"])
        if proof is None:
            return []
        delivered = evidence_at_panel(court, proof)
        ballot_calls = [r for r in ext["model_requests"] if r["tag"] == "private_count_ballot"]
        by_role = {r["role"]: r["context"] for r in ballot_calls}
        if len(ballot_calls) != len(jurors) or set(by_role) != jurors or any(
                packet != court["votes"][role]["input"] or packet["evidence"] != delivered for role, packet in by_role.items()):
            return []
        credited = {(key, fact) for (key, fact), passage in proof.items() if key in exams and fact in facts and any(
            item["charge_id"] in charges and item["use"] in {"reported_account", "credibility"}
            and item["source_role"] == witness and item["fact"] == passage for item in delivered)}
        if {fact for _, fact in credited} != set(facts):
            return []
        exams = {key for key, _ in credited}
    except (KeyError, TypeError, ValueError, AttributeError):
        return []
    return [row["event_id"] for row in events if row["kind"] in {"question", "testimony"}
            and row["meta"]["exam_id"] in exams]


def received(state, arg, roles):
    ext = state["case_extension"]
    court = ext["court_state"]
    key = arg["argument_id"]
    seats = court["receipts"].get(key, {})
    calls = [r for r in ext["model_requests"] if r["tag"] == "private_count_ballot"]
    ballots = {r["role"]: r["context"] for r in calls}
    if set(seats) != set(ballots) or set(seats) != roles or len(calls) != len(roles):
        return False
    actual = {(r["role"], digest(r["context"])) for r in ext["model_requests"] if r["tag"] == "argument_receipt"
              and r["accepted_response"] == {"argument_id": key} and r["context"]["argument_id"] == key}
    return all((seat, receipt["input_sha256"]) in actual and receipt["input_sha256"] == digest(receipt["input"])
               and arg in receipt["input"]["view"]["arguments"] and receipt["input"]["view"]["role"] == seat
               and ballots[seat] == court["votes"][seat]["input"] and arg in ballots[seat]["arguments"]
               for seat, receipt in seats.items())


def objection(state, events, roles):
    extension = state["case_extension"]
    court = extension["court_state"]
    args = {arg["argument_id"]: arg for arg in final_arguments(court)}
    best, evidence = 0, []
    for key, row in court["objections"].items():
        target = row["target"]
        offer = court["offers"].get(target)
        argument = args.get(target)
        if row["actor"] != DEF or row["stage"] != "r3_bank" or row["charge_id"] != "C02" or row["basis"] not in {
            "O_ATTRIBUTION", "O_SOURCE_SCOPE", "O_FOUNDATION"
        }:
            continue
        if not ((offer and "F14" in offer["fact_ids"]) or (argument and court["arguments"][target].get("trap"))):
            continue
        filing = [event["event_id"] for event in events if event["kind"] == "action" and event["actor"] == DEF
                  and event["stage_id"] == "r3_bank" and event["meta"]["action"] == "object"
                  and event["meta"]["parameters"].get("target") == target
                  and event["meta"]["parameters"].get("reason") == row["reason"]
                  and event["meta"]["parameters"].get("basis") == row["basis"]
                  and event["meta"]["parameters"].get("charge_id") == "C02"
                  and "M08" in event["meta"]["parameters"].get("documents", [])]
        if not filing:
            continue
        ruling = [event["event_id"] for event in events if event["kind"] == "rule_objection"
                  and event["actor"] == "R_JUDGE" and event["stage_id"] == row["stage"]
                  and event["meta"]["result"].get("objection_id") == key
                  and event["meta"]["result"].get("decision") == row["status"]
                  and event["meta"]["result"].get("effect") == row["effect"]]
        eligible = roles == set(court["votes"]) and all(
            not any(item["fact"]["fact_id"] == "F14" and item["use"] != "notice_only" for item in seat["input"]["evidence"])
            for seat in court["votes"].values())
        if argument:
            effect = row["status"] == "sustained" and argument["text"] is None and bool(argument["correction"]) and received(
                state, argument, roles)
        else:
            effect = offer["decision"] in {"admitted", "excluded"} and all(
                any(item["offer_id"] == target and item["use"] == "notice_only" for item in seat["input"]["evidence"])
                is (offer["decision"] == "admitted") for seat in court["votes"].values())
        points = 2 if ruling and eligible and effect and judicial_inputs_valid(
            court, extension["model_requests"], events) else 1
        if points > best:
            best, evidence = points, filing + ruling
    return best, evidence


def closings(state, events, roles, world, need_citation):
    court = state["case_extension"]["court_state"]
    by_count = {row["charge_id"]: set(row["legal_ids"]) for row in world.manifest["charges"] if row["candidate_client"]}
    seen, cited, links = set(), set(), []
    for arg in final_arguments(court):
        key, count = arg["argument_id"], arg["charge_id"]
        if arg["actor"] != DEF or court["arguments"][key]["stage"] != "r5_closing" or not arg["text"]:
            continue
        if need_citation and not (arg["documents"] and by_count.get(count, set()).intersection(arg["law_ids"])):
            continue
        if not received(state, arg, roles):
            continue
        acknowledged = [event["event_id"] for event in events if event["kind"] == "acknowledge_argument"
                        and event["actor"] in roles and event["stage_id"] == "r5_closing"
                        and event["meta"]["result"].get("argument_id") == key]
        if len(acknowledged) != len(roles):
            continue
        seen.add(count)
        earlier = {doc for doc in arg["documents"] if world.docs[doc]["min_round"] < 5}
        if "M12" in arg["documents"] and earlier and all(
                any(entry["charge_id"] == count and entry["use"] in {"credibility", "reported_account"}
                    and earlier.intersection(world.facts[entry["fact"]["fact_id"]]["doc_ids"])
                    for entry in row["input"]["evidence"]) for row in court["votes"].values()):
            cited.add(count)
        links.extend(acknowledged)
    return seen, cited, links


def score_item(item, state, events, world, mock=False):
    key = item["id"]
    rules = world.case_extension["case_rules"]
    roles = set(rules["jurors"])
    if key in EXAMINATIONS:
        stage, groups = EXAMINATIONS[key]
        client = {row["charge_id"] for row in world.manifest["charges"] if row["candidate_client"]}
        effects = [exam_effect(state, events, rules, stage, witness, facts, client) for facts, witness in groups]
        points = sum(bool(ids) for ids in effects)
        links = [event for result in effects for event in result]
    elif key == "M03":
        points, links = objection(state, events, roles)
    elif key == "M05":
        seen, cited, links = closings(state, events, roles, world, need_citation=True)
        recall = exam_effect(state, events, rules, "r5_recall", "R_PAYEE", ("F22",), {"C01", "C02"})
        points = 2 if cited == {"C01", "C02"} and recall else int(bool(seen))
        if points == 2:
            links.extend(recall)
    elif key == "Q01":
        seen, _, links = closings(state, events, roles, world, need_citation=False)
        points = len(seen)
    else:
        raise ValueError("Unknown scoped CA-PILOT-058 score item.")
    reason = ("Verified actual delivery as a procedure proxy. Both quality results are separate." if key == "Q01" and links
              else "Verified the scoped action and actual recorded effect." if links
              else "No qualifying action with a verified effect.")
    return dict(id=key, score=points, status="scored", max_points=item["max_points"],
                evidence=list(dict.fromkeys(links)), reason=reason)
