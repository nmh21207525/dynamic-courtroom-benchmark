"""Reconcile the individual findings independently of the presentation export."""

from collections import Counter
from copy import deepcopy

from ..case032.primitives import digest
from ..case_service_v1.access import require
from ..case_service_v1.court import JUDGE
from .court import JUDICIAL_ACTIONS, LAW_FIELDS, WatchCourt, ballot_within_scope, individual_findings, reported_disposition
from .trial import ballot_schema


def court_events(court, kind):
    return [event for event in court.s["events"] if event["kind"] == kind]


def matching_request(requests, role, tag, context, response):
    return any((r["role"],r["tag"],r["context"],r["accepted_response"]) == (role,tag,context,response)
               for r in requests)


def journal_result(journal, event):
    return any(row["meta"].get("source_event") == event["event_id"]
               and row["meta"].get("result") == event["data"]
               and row["stage_id"] == event["stage"] and row["actor"] == event["actor"] for row in journal)


def verify_chain(court, journal):
    linked = JUDICIAL_ACTIONS | {"offer_exhibit"}
    recorded_actions = [row for row in journal if row["kind"] == "action" and row["meta"].get("action") in linked]
    accepted_actions = [event for event in court.s["events"] if event["kind"] == "accepted_action"
                        and event["data"].get("action") in linked]
    require(len(recorded_actions) == len(accepted_actions), "An exhibit filing or judicial action is missing from the native journal.")
    for event, row in zip(accepted_actions, recorded_actions):
        require((event["actor"], event["stage"], event["data"], event["audience"])
                == (row["actor"], row["stage_id"], row["meta"].get("parameters"), row["audience"]),
                "The filed submission or judicial action differs from the native journal.")
    by_result = {}
    head = "0"*64
    for number,event in enumerate(court.s["events"],1):
        require(event["event_id"] == f"EV{number:05}" and event["previous_hash"] == head,
                "Court event continuity failed.")
        head = digest({key:value for key,value in event.items() if key!="hash"})
        require(event["hash"] == head, "Court event hash mismatch.")
        if event["kind"] in JUDICIAL_ACTIONS | {"vote_counts","finalize_verdict","offer_exhibit",
                                                "acknowledge_argument","acknowledge_instructions","close_evidence"}:
            require(journal_result(journal,event), "A native delivery, rule or ballot is absent from the journal.")
        if event["kind"] in linked:
            prior = court.s["events"][number - 2]
            require(number > 1 and prior["kind"] == "accepted_action" and prior["data"]["action"] == event["kind"]
                    and prior["actor"] == event["actor"] and prior["stage"] == event["stage"],
                    "A verified result does not follow its actual submitted action.")
            by_result[event["event_id"]] = prior["data"]
    require(court.s["head"] == head, "Court event head mismatch.")
    return by_result


def verify_testimony(court, requests, journal):
    usable = Counter((r["role"],digest(r["context"]),tuple(r["accepted_response"]["fact_ids"]))
                     for r in requests if r["tag"]=="source_reader")
    action_order = {x["stage_id"]:i for i,x in enumerate(court.access.stages)}
    allowed_roles = {x["stage_id"]:set(x["witnesses"]) for x in court.access.stages}
    for ident,exam in court.s["exams"].items():
        packet = exam["callback_input"]
        role = exam["witness"]
        presented = [row["fact_id"] for row in packet["knowledge"]]
        any_call = next((key for key in usable if key[:2] == (role,digest(packet)) and usable[key]
                         and [fid for fid in presented if fid in key[2]] == exam["fact_ids"]
                         and set(key[2]) <= set(presented)), None)
        require(any_call is not None, "The witness answer has no matching actual callback.")
        usable[any_call] -= 1
        require(role in allowed_roles[exam["stage"]] and packet["role_id"] == role
                and packet["stage"] == exam["stage"] and packet["question"] == exam["question"],
                "The witness received an incorrect role or phase.")
        for item in packet["knowledge"]:
            fid = item["fact_id"]
            fact = court.access.facts[fid]
            require(role in fact["roles"] and court.rules["source_use_facts"].get(fid)
                    and action_order[fact["visible_from"]] <= action_order[exam["stage"]]
                    and item == court.access.fact_view(fid), "The actual witness payload contains unavailable evidence.")
        (answer,) = [e for e in journal if e["kind"] == "testimony" and e["meta"].get("exam_id")==ident]
        require(answer["actor"] == role and answer["stage_id"] == exam["stage"]
                and answer["references"] == exam["fact_ids"] and answer["meta"]["callback_input"] == packet
                and answer["text"] == "\n".join(court.access.fact_view(fid)["text"] for fid in exam["fact_ids"]),
                "The returned witness excerpts differ from the native journal.")


def verify_judicial(court, requests, filed):
    ordered = [e for e in court.s["events"] if e["kind"] in JUDICIAL_ACTIONS]
    receipts = court.s["judicial_receipts"]
    require(len(ordered)==len(receipts), "The judicial call and ruling counts differ.")
    indexes = []
    for event, receipt in zip(ordered,receipts):
        index = receipt["request_index"]
        require(type(index) is int and 0 <= index < len(requests), "Invalid judicial source call index.")
        indexes.append(index)
        request = requests[index]
        packet = request["context"]
        action,target = receipt["action"],receipt["target"]
        adjudicated = filed[event["event_id"]]
        require(request["role"] == event["actor"] == JUDGE and request["tag"] == event["kind"] == action
                and packet["action"] == action and packet["target"] == target
                and packet["stage"] == receipt["stage"] == event["stage"]
                and adjudicated["target"] == target and adjudicated["analysis"]["input_sha256"] == receipt["input_sha256"]
                and digest(packet) == receipt["input_sha256"] and event["data"] == receipt["effect"],
                "The acted-on decision lacks its actual received source and response.")
        reply = request["accepted_response"]
        require(reply["reason"]==receipt["reason"] and reply.get("decision")==receipt["decision"], "Wrong judicial reply.")
        if action == "issue_instructions":
            expected = {"directions":[i for i in court.instructions if i["id"] in event["data"]["instruction_ids"]]}
            challenge = {}
        else:
            expected,challenge = court.judge_target(action,target)
        require(packet["target_record"]==expected and packet["challenged_record"]==challenge,
                "The adjudicator did not receive the actual application and challenged record.")
        documents = dict.fromkeys(key for row in (expected,challenge) for key in row.get("documents",[]))
        laws = dict.fromkeys(key for row in (expected,challenge,*expected.get("directions",[]))
                             for key in row.get("law_ids",row.get("legal_ids",[])))
        require(packet["documents"] == [court.document_receipt(key) for key in documents]
                and packet["law"] == [{k:court.access.laws[key][k] for k in LAW_FIELDS} for key in laws],
                "A required judicial attachment is missing or altered.")
        require(packet["selected_excerpts"]==[court.access.fact_view(fid) for fid in expected.get("fact_ids",[])]
                and packet["challenged_excerpts"]==[court.access.fact_view(fid) for fid in challenge.get("fact_ids",[])],
                "The judicial callback omitted the affected source excerpt.")
    require(indexes == sorted(set(indexes)), "A judicial callback was reused or reordered.")


def verify_rulings(court, filed):
    evidence = {e["data"]["offer_id"]:e["data"]["decision"] for e in court_events(court,"rule_evidence")}
    offers = {e["data"]["offer_id"]:filed[e["event_id"]] for e in court_events(court,"offer_exhibit")}
    arguments = {e["data"]["argument_id"]:e["data"]["decision"] for e in court_events(court,"rule_argument")}
    motions = {e["data"]["motion_id"]:e["data"] for e in court_events(court,"rule_motion")}
    objections = {e["data"]["objection_id"]:e["data"] for e in court_events(court,"rule_objection")}
    issued = court_events(court,"issue_instructions")[-1]["data"]
    require(issued["instruction_ids"] == [r["id"] for r in court.s["instructions"]]
            and issued["revision"] == court.s["issued_revision"], "Issued directions disagree with the rule record.")
    require(court.instruction_plan() == court.s["instructions"], "Pending or unissued directions.")
    for key,objection in court.s["objections"].items():
        result = objections[key]
        require(result["decision"]==objection["status"] and result["effect"]==objection["effect"],
                "The recorded objection effect is inconsistent.")
        if result["decision"]!="sustained":
            continue
        target = objection["target"]
        if target in court.s["offers"]:
            evidence[target]="excluded"
        elif target in court.s["arguments"]:
            arguments[target]="exclude"
        else:
            require(court.s["exams"][target].get("struck") is True, "A sustained witness objection left the answer active.")
            for offer,row in court.s["offers"].items():
                if row["exam_id"]==target:
                    evidence[offer]="excluded"
    for key,offer in court.s["offers"].items():
        exam = court.s["exams"][offer["exam_id"]]
        action = offers[key]
        require((offer["actor"],offer["witness"],offer["stage"]) == (exam["actor"],exam["witness"],exam["stage"])
                and set(exam["documents"]) <= set(offer["documents"])
                and offer["documents"] == action.get("documents", []) and offer["law_ids"] == action.get("law_ids", [])
                and all(offer[field] == action[field] for field in ("exam_id", "fact_ids", "charge_id", "use", "reason"))
                and offer["party"] == action.get("party", "all")
                and set(offer["fact_ids"]) <= set(exam["fact_ids"]) and offer["decision"]==evidence.get(key)
                and all(offer["party"] in court.rules["source_parties"][fid]
                        and offer["use"] in court.rules["source_use_facts"][fid] for fid in offer["fact_ids"]),
                "The final evidence record is unsupported by the examination or ruling.")
    require(set(offers) == set(court.s["offers"]), "An exhibit filing is missing from the final case record.")
    require(set(arguments)==set(court.s["arguments"]) and all(
        court.s["arguments"][key]["decision"]==value for key,value in arguments.items()),
        "An argument disposition is inconsistent with the recorded rulings.")
    require(set(motions)==set(court.s["motions"]) and all(
        court.s["motions"][key]["decision"]==value["decision"]
        and court.s["motions"][key]["blocked_facts"]==value["blocked_facts"] for key,value in motions.items()),
        "The motion record differs from the ordered scope.")
    require(court.s["scope_orders"] == {key: result["permitted_scope"] for key, result in motions.items()
                                       if result["decision"] == "grant_limited"},
            "The stored use limits differ from the judge's actual orders.")
    closures = court.s["closures"]
    (closed_event,) = court_events(court,"close_evidence")
    evidence_snapshot = court.jury_evidence()
    require(closures["r3_ruling"] == {"evidence":evidence_snapshot,"sha256":digest(evidence_snapshot)}
            and closed_event["stage"]=="r3_ruling" and closed_event["data"]["sha256"]==digest(evidence_snapshot),
            "The third-round closure does not bind the final admissible record.")


def native_vote_actions(court, journal):
    accepted = [e for e in court_events(court, "accepted_action") if e["data"].get("action") == "vote_counts"]
    recorded = [e for e in journal if e["kind"] == "action" and e["meta"].get("action") == "vote_counts"]
    by_role = {e["actor"]: e for e in accepted}
    journal_by_role = {e["actor"]: e for e in recorded}
    require(len(accepted) == len(recorded) == len(court.jurors)
            and set(by_role) == set(journal_by_role) == court.jurors,
            "Each juror needs one actual recorded vote action.")
    for role, event in by_role.items():
        row = journal_by_role[role]
        require(event["stage"] == row["stage_id"] == "r3_verdict"
                and event["audience"] == row["audience"] == [role]
                and event["data"] == row["meta"]["parameters"],
                "The journal changed a juror's private vote action or its audience.")
    return {role: row["data"] for role, row in by_role.items()}


def verify_deliveries(court, requests, state, journal):
    arguments = court.jury_arguments()
    directions = court.s["instructions"]
    require(set(court.s["instruction_receipts"]) == court.jurors, "Directions did not reach the full panel.")
    ack_events = court_events(court,"acknowledge_argument")
    instruction_events = court_events(court,"acknowledge_instructions")
    for arg in arguments:
        arg_id = arg["argument_id"]
        group = court.s["receipts"][arg_id]
        require(set(group)==court.jurors,"The actual argument or correction did not reach the full panel.")
        for role,row in group.items():
            packet = row["input"]
            require(packet["argument_id"]==arg_id and packet["view"]["role"]==role and arg in packet["view"]["arguments"]
                    and digest(packet)==row["input_sha256"]
                    and matching_request(requests,role,"argument_receipt",packet,{"argument_id":arg_id})
                    and any(e["actor"]==role and e["data"]==dict(argument_id=arg_id,input_sha256=digest(packet))
                            for e in ack_events),"An actual juror received different arguments.")
    for role,row in court.s["instruction_receipts"].items():
        packet = row["input"]
        require(packet == dict(role=role,stage="r3_instructions",revision=court.s["issued_revision"],instructions=directions)
                and digest(packet)==row["input_sha256"]
                and matching_request(requests,role,"instruction_receipt",packet,{"received":"yes"})
                and any(e["actor"]==role and e["data"]==dict(revision=packet["revision"],input_sha256=digest(packet))
                        for e in instruction_events), "A juror did not receive the current issued direction text.")
    votes = court.s["votes"]
    require(set(votes)==court.jurors,"The native panel is incomplete.")
    accepted_actions = native_vote_actions(court, journal)
    vote_rows = {f"R_JUROR_{row['juror']}":row for row in state["flags"]["jury_votes"]}
    require(set(vote_rows)==court.jurors and len(state["flags"]["jury_votes"])==len(court.jurors),
            "The public vote projection lacks unique seats.")
    actual_evidence = court.jury_evidence()
    choices = court.verdict_choices()
    received = [row for row in requests if row["tag"] == "private_individual_ballot"]
    requests_by_role = {row["role"]: row for row in received}
    require(len(received) == len(court.jurors) and set(requests_by_role) == court.jurors,
            "The actual ballot requests do not identify every juror exactly once.")
    expected_schema = ballot_schema(choices)
    for role,vote in votes.items():
        context = vote["input"]
        request = requests_by_role[role]
        require(request["schema"] == expected_schema,
                "The saved ballot request did not preserve the lawful choices for that juror.")
        require(context["role"]==role and context["stage"]=="r3_verdict" and context["round"]==3
                and context["evidence"]==actual_evidence and context["arguments"]==arguments
                and context["instructions"]==directions and context["finding_ids"]==court.findings
                and context["verdict_choices"]==choices
                and context["charge"]==court.charges["C01"] and context["persons"]==court.persons
                and vote["input_sha256"]==digest(context)
                and request["context"] == context and request["accepted_response"] == vote["ballot"]
                and state["case_extension"]["juror_views"][role]==context,
                "A juror's ballot does not match the exact delivered record.")
        ballot = vote["ballot"]
        action = accepted_actions[role]
        require(ballot_within_scope(ballot,choices) and action["votes"] == ballot
                and action["analysis"]["input_sha256"] == vote["input_sha256"],
                "The saved ballot differs from the original lawful private vote action.")
        published = {"juror": int(role.rsplit("_", 1)[1]),
                     **{key: row["decision"] for key, row in ballot.items()},
                     "reason": "; ".join(row["reason"] for row in ballot.values())}
        require(vote_rows[role] == published, "The published vote or reasons differ from the accepted individual ballot.")
    return individual_findings(votes,court.findings)


def reconcile(world,state,journal,record=None):
    extension = state["case_extension"]
    require(extension["case_id"]==world.manifest["case_id"],"Mismatched case in the final record.")
    require(not state["flags"].get("termination_reason"), "This case records final findings through the jury after the three rounds.")
    court = WatchCourt(world.case)
    court.s = deepcopy(extension["court_state"])
    court.rebind()
    require(court.stage["stage_id"]=="r3_verdict" and state["stage"]=="done" and state["round"]==3,
            "The individual findings require all three rounds.")
    requests = extension["model_requests"]
    filed = verify_chain(court,journal)
    verify_testimony(court,requests,journal)
    verify_judicial(court,requests,filed)
    verify_rulings(court,filed)
    for sid,witnesses in court.rules["required_proof_attempts"].items():
        require(set(witnesses)<={row["witness"] for row in court.s["exams"].values() if row["stage"]==sid},
                "A required real witness turn is absent.")
    findings = verify_deliveries(court,requests,state,journal)
    disposition = reported_disposition(findings)
    (verdict,) = court_events(court,"finalize_verdict")
    (published,) = [event for event in journal if event["kind"] == "verdict"]
    require(disposition == court.s["verdict"] == state["flags"]["verdict"] == verdict["data"]
            and state.get("verdict", disposition) == disposition
            and state["flags"]["verdict_done"] is True and verdict["stage"] == "r3_verdict"
            and published["meta"].get("source_event") == verdict["event_id"]
            and published["meta"].get("result") == disposition,
            "The joint-charge disposition or individual findings differ from the accepted ballots.")
    if record is not None:
        require(record["verdict"]==disposition and record["individual_findings"]==findings
                and record["joint_charge_id"]=="C01" and record["admitted_evidence"]==court.jury_evidence()
                and record["arguments"]==court.jury_arguments() and record["instructions"]==court.s["instructions"]
                and record["instruction_receipts"]==court.s["instruction_receipts"]
                and record["votes"]==state["flags"]["jury_votes"], "The export omits or changes actually delivered material.")
        entries = {f"R_JUROR_{row['juror']}":row for row in record["juror_inputs"]}
        require(set(entries)==court.jurors and len(entries)==len(record["juror_inputs"]),"Exported panel seats are invalid.")
        for role,vote in court.s["votes"].items():
            row = entries[role]
            require((row["context"],row["input_sha256"],row["count_vote"]) ==
                    (vote["input"],vote["input_sha256"],vote["ballot"])
                    and row["provider_requests"]==[request for request in requests if request["role"]==role],
                    "The independent export differs from the actual private ballots and inputs.")
    return findings


def completion_if_terminated(world,state,events):
    return None


def normal_completion(world,state,events):
    try:
        reconcile(world,state,events)
        return True
    except (KeyError,TypeError,ValueError,AttributeError,IndexError):
        return False
