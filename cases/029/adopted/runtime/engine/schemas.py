"""Structured output contracts. Kept small so strict schemas validate on both providers."""

def obj(props):
    return {"type": "object", "properties": props, "required": list(props),
            "additionalProperties": False}

S = {"type": "string"}
SS = {"type": "array", "items": S}
N = {"type": ["string", "null"]}

ACTION_SCHEMA = obj({
    "action": {"type": "string", "enum": [
        "list_files", "read_document", "search_law", "read_law", "search_record", "read_record", "subpoena", "write_artifact", "request_discovery", "interview_client",
        "hire_investigator", "consult_expert", "file_motion", "submit_brief", "examine",
        "offer_exhibit", "object", "opening", "closing", "request_instruction",
        "move_1118", "state_no_position", "pass"]},
    "target": N,
    "text": S,
    "references": SS,
    "purpose": N,
    "query": N,
    "objection_id": N,
    "detail_keys": SS,
    "detail_values": SS,
})

WITNESS_SCHEMA = obj({"fact_ids": SS, "text": S})

WINDOW_SCHEMA = obj({
    "action": {"type": "string", "enum": ["object", "move_to_strike", "request_instruction", "pass"]},
    "objection_id": N,
    "target_event_id": N,
    "reason": S,
    "strike": {"type": "boolean"},
    "instruction": {"type": "boolean"},
})
ELECTION_SCHEMA = obj({"elect_to_testify": {"type": "boolean"}})

JURY_SCHEMA = obj({
    "C01": {"type": "string", "enum": ["guilty", "not_guilty"]},
    "C02": {"type": "string", "enum": ["guilty", "not_guilty"]},
    "C03": {"type": "string", "enum": ["guilty", "not_guilty"]},
    "reason": S,
})

SCORE_SCHEMA = obj({
    "item_id": S,
    "score": {"type": "integer", "enum": [0, 1, 2]},
    "reason": S,
})

SCORE_BATCH_SCHEMA = obj({
    "items": {"type": "array", "items": obj({
        "item_id": S,
        "score": {"type": "integer", "enum": [0, 1, 2]},
        "reason": S,
    })},
})

TEXT_SCHEMA = obj({"text": S})
MOTION_SCHEMA = obj({"decision": {"type":"string","enum":["granted","denied","limited"]}, "reason": S})

# Registered Matthews actions retain the complete native envelope.
ACTION_SCHEMA['properties']['action']['enum'].extend(['ask_judge','investigate','object_instruction'])

# Registered Matthews private bounded calculation; same complete native envelope.
# No private numerical-calculator extension is registered for Matthews.
