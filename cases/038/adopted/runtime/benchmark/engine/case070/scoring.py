"""Score receipt-backed observable work through the shared rubric contract."""

from ..case_service_v1.scoring import case_applicable, completion_if_terminated
from ..output_exports import configured_jurors
from ..case_service_v1.jury_reconciliation import reconciled_jury_outcome
from .engine import COUNTS
from .panel import CASE, final_arguments


DEF = "R_DEFENSE"
EXAM_ITEMS = {
    "M01": (
        {("r1_foundation", "R_MANAGER", "F06")},
        {("r1_foundation", "R_MANAGER", "F07")},
    ),
    "M02": (
        {("r2_first_employee", "R_FIRST", "F08")},
        {("r2_first_employee", "R_FIRST", "F10"), ("r2_first_employee", "R_TRAVELLER", "F12")},
    ),
    "M03": (
        {("r3_second_employee", "R_SECOND", "F13"), ("r3_second_employee", "R_SECOND", "F14")},
        {("r4_crown_close", "R_SECOND", "F15")},
    ),
}
ALLOWED_COUNTS = {"M01": set(COUNTS), "M02": {"C01"}, "M03": {"C02"}}
COUNT_REFS = {
    "C01": {"F06", "F07", "F08", "F09", "F10", "F11", "F12", "F19", "F21", "F23", "F24", "F25", "F27", "F30", "F31"},
    "C02": {"F06", "F07", "F13", "F14", "F15", "F19", "F20", "F21", "F23", "F26", "F27", "F29", "F31"},
}


def normal_completion(world, state, events):
    return reconciled_jury_outcome(CASE, state, configured_jurors(world), events)


def audience_evidence(court, seats):
    if set(court["votes"]) != seats:
        return set()
    collections = [{(row["offer_id"], row["charge_id"], row["fact"]["fact_id"], row["use"])
                    for row in vote["input"]["evidence"] if row["use"] in {"reported_account", "credibility"}}
                   for vote in court["votes"].values()]
    return set.intersection(*collections) if collections else set()


def exam_links(court, events, received, group, counts):
    qualifying = {}
    for offer_id, count, fact, use in received:
        offer = court["offers"][offer_id]
        exam = court["exams"][offer["exam_id"]]
        if (count in counts and offer["actor"] == exam["actor"] == DEF and offer["decision"] == "admitted"
                and offer["use"] == use and offer["charge_id"] == count and fact in offer["fact_ids"]
                and fact in exam["fact_ids"] and not exam.get("struck")
                and (exam["stage"], exam["witness"], fact) in group):
            qualifying.setdefault(offer["exam_id"], set()).add(fact)
    return [event["event_id"] for event in events if event["kind"] == "testimony"
            and qualifying.get(event["meta"]["exam_id"], set()).intersection(event["references"])]


def instruction_links(court, events, received, world, target, count=None):
    if not court["votes"] or not all(any(i["id"] == target for i in ballot["input"]["instructions"])
                                    for ballot in court["votes"].values()):
        return []
    # The journal stores the stable ID returned by the immediately preceding filing.
    pending = None
    links = []
    relevant_laws = {"L_INDUCEMENT"} if count else {"L_INDUCEMENT", "L_BURDEN", "L_VOLUNTARY"}
    for event in events:
        if event["kind"] == "action" and event["meta"]["action"] == "request_instruction":
            params = event["meta"]["parameters"]
            pending = event if event["actor"] == DEF and params["target"] == target else None
        if event["kind"] != "request_instruction" or not pending:
            continue
        request_id = event["meta"]["result"]["request_id"]
        params = pending["meta"]["parameters"]
        actual = court["instruction_requests"][request_id]
        if (actual["actor"] == DEF and actual["instruction_id"] == target and actual["decision"] == "give"
                and actual["reason"] == params["reason"] and relevant_laws.intersection(params.get("law_ids", ()))):
            if count is None or any(c == count and fact in COUNT_REFS[count] and
                    set(world.facts[fact]["doc_ids"]).intersection(params.get("documents", ()))
                    for _, c, fact, _ in received):
                rulings = [row["event_id"] for row in events if row["kind"] == "rule_instruction"
                           and row["actor"] == "R_JUDGE" and row["meta"]["result"]["request_id"] == request_id
                           and row["meta"]["result"]["decision"] == "give"]
                if rulings:
                    links.extend([pending["event_id"], *rulings])
        pending = None
    return links


def directed_motion_links(court, events, count):
    target = f"MO_NO_CASE_{count}"
    required_instruction = f"JI_ACQUIT_{count}"
    if not court["votes"] or not all(any(i["id"] == required_instruction for i in vote["input"]["instructions"])
                                    for vote in court["votes"].values()):
        return []
    motions = {key for key, motion in court["motions"].items()
               if motion["actor"] == DEF and motion["target"] == target and motion["decision"] == "grant"}
    return [event["event_id"] for event in events if event["kind"] == "rule_motion"
            and event["meta"]["result"]["motion_id"] in motions and event["meta"]["result"]["decision"] == "grant"]


def closing_support(court, events, received, world, count, seats):
    response = []
    eligible = {doc for _, c, fact, purpose in received if c == count and fact in COUNT_REFS[count]
                and purpose == "reported_account" for doc in world.facts[fact]["doc_ids"]}
    for arg in final_arguments(court):
        key = arg["argument_id"]
        if (arg["actor"] != DEF or arg["kind"] != "closing" or arg["charge_id"] != count or not arg["text"]
                or not eligible.intersection(arg["documents"]) or not {"L_INDUCEMENT", "L_BURDEN"}.intersection(arg["law_ids"])):
            continue
        actual = [row for row in events if row["kind"] == "acknowledge_argument"
                  and row["stage_id"] == "r4_closing" and row["meta"]["result"]["argument_id"] == key]
        if len(actual) == len(seats) and {row["actor"] for row in actual} == seats:
            response.extend(row["event_id"] for row in actual)
    return response


def score_item(item, state, events, world, mock=False):
    ident = item["id"]
    court = state["case_extension"]["court_state"]
    seats = set(world.case_extension["case_rules"]["jurors"])
    # Shared completion first checks independent reader, court and jury receipts.
    received = audience_evidence(court, seats)
    groups = []
    if ident in EXAM_ITEMS:
        groups = [exam_links(court, events, received, group, ALLOWED_COUNTS[ident]) for group in EXAM_ITEMS[ident]]
    elif ident == "M04":
        links = []
        for count, testimony in world.case_extension["case_rules"]["m04_testimony"].items():
            group = {("r4_defense", witness, fact) for witness, facts in testimony.items() for fact in facts}
            scoped = {entry for entry in received if entry[1] == count and
                      entry[3] in testimony.get(court["offers"][entry[0]]["witness"], {}).get(entry[2], ())}
            links.extend(exam_links(court, events, scoped, group, {count}))
        groups = [links, instruction_links(court, events, received, world, "JI_SCOPE")]
    elif ident == "M05":
        groups = [instruction_links(court, events, received, world, instruction, count) or
                  directed_motion_links(court, events, count)
                  for count, instruction in world.case_extension["case_rules"]["count_direction_ids"].items()]
    elif ident == "Q01":
        groups = [closing_support(court, events, received, world, count, seats) or
                  directed_motion_links(court, events, count) for count in COUNTS]
    else:
        raise ValueError("Unknown case-specific score item.")
    links = list(dict.fromkeys(event for group in groups for event in group))
    finding = ("Verified independent count delivery as a procedure proxy. Legal quality is evaluated separately."
               if ident == "Q01" and links else "Verified actual defense action and the applicable recipient effect."
               if links else "No qualifying defense action with the required effect was verified.")
    return dict(id=ident, score=sum(bool(group) for group in groups), status="scored",
                max_points=item["max_points"], evidence=links, reason=finding)
