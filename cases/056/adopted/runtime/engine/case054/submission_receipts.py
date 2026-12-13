"""Connect directions and delivered lawyer submissions to their original callback inputs."""

from collections import Counter

from ..case032.primitives import digest


JUDGE_ACTIONS = {"rule_evidence", "rule_motion", "rule_objection", "rule_argument", "rule_instruction",
                 "issue_instructions", "answer_clarification"}
READ_FIELDS = {"read_document": ("documents", "doc_id"), "read_law": ("law", "legal_id")}


def judicial_inputs_valid(court, calls, journal):
    pending = [call for call in calls if call["tag"] in JUDGE_ACTIONS]
    expected = [(row["stage"], row["data"]) for row in court["events"] if row["actor"] == "R_JUDGE"
                and row["kind"] == "accepted_action" and row["data"]["action"] in JUDGE_ACTIONS]
    if len(pending) != len(expected):
        return False
    position = 0
    read = {"documents": {}, "law": {}}
    for row in journal:
        if row["actor"] != "R_JUDGE":
            continue
        kind, meta = row["kind"], row["meta"]
        if kind in {"tool_result", *READ_FIELDS} and meta.get("tool") in READ_FIELDS:
            group, key = READ_FIELDS[meta["tool"]]
            if row["audience"] != ["R_JUDGE"] or row["references"] != [meta[key]]:
                return False
            read[group][meta[key]] = row["text"]
        if kind != "action" or meta["action"] not in JUDGE_ACTIONS:
            continue
        if position >= len(pending):
            return False
        action = meta["parameters"]
        call = pending[position]
        stage, recorded = expected[position]
        position += 1
        packet = call["context"]
        if (action != recorded or row["stage_id"] != stage or call["role"] != "R_JUDGE"
                or call["tag"] != action["action"] or packet["action"] != action["action"]
                or packet["target"] != action["target"] or packet["view"]["role"] != "R_JUDGE"
                or packet["view"]["stage"] != stage or call["accepted_response"] != {
                    key: action[key] for key in ("reason", "decision") if key in action}):
            return False
        for group, field in READ_FIELDS.values():
            rows = packet["read_sources"][group]
            if len(rows) != len(read[group]) or {source[field]: source["text"] for source in rows} != read[group]:
                return False
    return position == len(pending)


def acknowledged_arguments_valid(court, calls, journal, roles):
    entries = court["receipt_history"]
    actual = Counter()
    for call in calls:
        if call["tag"] != "argument_receipt":
            continue
        packet = call["context"]
        target, view = packet["argument_id"], packet["view"]
        if (call["role"] != view["role"] or call["role"] not in roles
                or call["accepted_response"] != {"argument_id": target}
                or sum(arg["argument_id"] == target for arg in view["arguments"]) != 1):
            return False
        actual[(target, call["role"], view["stage"], digest(packet))] += 1
    history, latest = [], {}
    for item in entries:
        target, role, stage, checksum, packet = (item[key] for key in ("argument_id", "role", "stage", "input_sha256", "input"))
        if (role not in roles or checksum != digest(packet) or packet["argument_id"] != target
                or packet["view"]["role"] != role or packet["view"]["stage"] != stage):
            return False
        history.append((target, role, stage, checksum))
        latest.setdefault(target, {})[role] = {"input_sha256": checksum, "input": packet}
    if Counter(history) != actual or latest != court["receipts"]:
        return False
    if {key for key, row in court["arguments"].items() if row["decision"] in {"deliver", "exclude"}} != set(latest):
        return False
    if any(set(group) != roles for group in latest.values()):
        return False
    logged = [(row["meta"]["result"]["argument_id"], row["actor"], row["stage_id"], row["meta"]["result"]["input_sha256"])
              for row in journal if row["kind"] == "acknowledge_argument" and row["audience"] == [row["actor"]]]
    return logged == history
