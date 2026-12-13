"""Prepare and reconcile source attachments for the case 063 judge."""

from copy import deepcopy


LAW_FIELDS = (
    "legal_id", "title", "text", "effective", "law_cutoff", "effective_basis",
    "historical_version", "application_restrictions",
)


def document_input(access, document, opened, heard):
    if document in opened:
        return {
            "doc_id": document, "text": access.paths[document].read_text(encoding="utf8"),
            "fact_ids": access.scope[document]["document_fact_ids"], "admission_effect": "none",
        }
    facts = heard[document]
    return {
        "doc_id": document, "fact_ids": facts,
        "text": "\n\n".join(access.facts[fact]["text"] for fact in facts),
        "basis": "actual_received_testimony", "admission_effect": "none",
    }


def attachment_ids(*submissions):
    documents = dict.fromkeys(
        doc for submission in submissions for field in ("documents", "cited_documents")
        for doc in submission.get(field, [])
    )
    laws = dict.fromkeys(law for submission in submissions for law in submission.get("law_ids", []))
    return list(documents), list(laws)


def law_input(access, law):
    return {key: deepcopy(access.laws[law][key]) for key in LAW_FIELDS}


def direction_sources(directions):
    return {"law_ids": [law for direction in directions for law in direction["legal_ids"]]}


def current_directions(directions, requests, live):
    withdrawn = {row["instruction_id"] for row in requests if row["decision"] == "withdraw"}
    return [row for row in directions if row["id"] not in withdrawn and set(row["charge_ids"]).intersection(live)]


def challenged_input(row):
    return {key: deepcopy(value) for key, value in row.items() if key != "callback_input"}
