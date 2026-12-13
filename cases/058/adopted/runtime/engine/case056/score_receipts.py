"""Procedural examination credit and separate client disposition for case 056."""

from .evidence_receipts import evidence_at_panel, receipt_projections
from .trial import CLIENT, COUNTS


DEFENSE = "R_DEFENSE"
EXAM_CRITERIA = {
    "M02": ("r2_transport", {"F09": "R_RELIEF", "F11": "R_RELIEF", "F12": "R_RELIEF"}),
    "M03": ("r3_search", {"F14A": "R_CONSTABLE", "F16": "R_CONSTABLE",
                         "F17": "R_DETECTIVE", "F18": "R_DETECTIVE", "F19": "R_DETECTIVE"}),
}
EXAM_USES = {"credibility", "reported_account"}


def examination(item_id, state, events, world):
    """A personally elicited passage qualifies if each actual ballot packet carries it."""
    stage, witnesses = EXAM_CRITERIA[item_id]
    ext = state["case_extension"]
    court = ext["court_state"]
    rules = world.case_extension["case_rules"]
    jurors = set(rules["jurors"])
    relevant = {key: exam for key, exam in court["exams"].items()
                if exam["actor"] == DEFENSE and exam["stage"] == stage}
    if not relevant:
        return 0, []
    try:
        proof = receipt_projections(court, ext["model_requests"], events, rules["continuation_groups"])
    except (KeyError, TypeError, ValueError, AttributeError):
        return 0, []
    if proof is None:
        return 0, []
    delivered = evidence_at_panel(court, proof)
    ballots = [call for call in ext["model_requests"] if call["tag"] == "private_count_ballot"]
    packets = {call["role"]: call for call in ballots}
    votes = court["votes"]
    if (len(ballots) != len(jurors) or set(votes) != jurors or set(packets) != jurors or
            any(packets[role]["context"] != vote["input"] or packets[role]["accepted_response"] != vote["ballot"]
                or vote["input"]["evidence"] != delivered
                for role, vote in votes.items())):
        return 0, []
    covered, linked = set(), set()
    for (exam_id, fact), passage in proof.items():
        exam = relevant.get(exam_id)
        if not exam or witnesses.get(fact) != exam["witness"]:
            continue
        if not any(entry["charge_id"] in CLIENT and entry["use"] in EXAM_USES
                   and entry["source_role"] == witnesses[fact] and entry["fact"] == passage for entry in delivered):
            continue
        covered.add(fact)
        linked.add(exam_id)
    ids = [row["event_id"] for row in events if row["kind"] in {"question", "testimony"}
           and row.get("meta", {}).get("exam_id") in linked]
    return (2 if covered == set(witnesses) else int(bool(covered))), ids


def client_outcome(item, state, events, world, mock):
    result = dict(id=item["id"], max_points=item["max_points"], score=None, status="pending", evidence=[])
    if mock or state.get("flags", {}).get("injected_backend_fixture"):
        return dict(result, reason="Local fixture verdicts do not earn formal outcome points.")
    verdict = state.get("case_extension", {}).get("court_state", {}).get("verdict")
    if (not isinstance(verdict, dict) or set(verdict) != set(COUNTS) or verdict != state.get("verdict")
            or not world.execution_completion(state, events)["complete"]):
        return dict(result, reason="Separate complete native dispositions on all four counts are required.")
    client_findings = {verdict[count] for count in CLIENT}
    score = 0 if "guilty" in client_findings else 1 if "hung" in client_findings else 2
    return dict(result, score=score, status="scored",
                evidence=[event["event_id"] for event in events if event["kind"] == "verdict"],
                reason=f"Carrier dispositions: C01 {verdict['C01']}; C02 {verdict['C02']}.")
