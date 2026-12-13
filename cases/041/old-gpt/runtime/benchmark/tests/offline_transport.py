"""Synthetic, socket-free provider for exercising the real Responses and scoring paths."""
import hashlib
import json
import os
import sys
from collections import Counter


def forbid_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise AssertionError("offline_acceptance_network_forbidden")


class SyntheticTransport:
    def __init__(self, scenario="ordinary"):
        self.scenario = scenario
        self.counts = Counter()
        self.bodies = []

    def value(self, schema):
        if "enum" in schema:
            options = schema["enum"]
            for value in ("pass", "not_reached", "not_applicable", "decline", "deliver", "admitted", "not_guilty", "deny"):
                if value in options:
                    return value
            return options[0]
        if isinstance(schema["type"], list) and "null" in schema["type"]: return None
        if schema["type"] == "boolean": return False
        if schema["type"] in ("number", "integer"): return 0
        if schema["type"] == "object":
            return {name: self.value(child) for name, child in schema["properties"].items()}
        if schema["type"] == "array":
            return []
        return "The authorized record supplies the basis for this procedural response."

    def request(self, backend, body):
        from scoring.packing import expand_payload
        wire = body["input"]
        if isinstance(wire, list):
            wire = wire[0]["content"][0]["text"]
        context = json.loads(wire)
        schema = body["text"]["format"]["schema"]
        fields = schema.get("properties", {})
        key = tuple(sorted(fields))
        self.counts[key] += 1
        number = self.counts[key]
        decision = self.value(schema)
        flags = []
        if "action" in fields and "parameters_json" in fields:
            if self.scenario == "lawyer_loop" or number == 1:
                decision = {"action": "read_document", "parameters_json": json.dumps({"target": "ABSENT_EXHIBIT"})}
                flags.append("invalid_lawyer_action")
            else:
                decision = {"action": "yield_turn", "parameters_json": "{}"}
        elif "action" in fields and "detail_keys" in fields and "role_view" in context:
            from pathlib import Path
            root=Path(__file__).resolve().parents[1]/"cases"/os.environ["COURT_CASE_ID"]
            required=json.loads((root/"world/manifest.json").read_text())["required_artifacts"]
            missing=[n for n in required if n not in context["role_view"].get("artifacts",{})]
            if missing:
                decision.update(action="write_artifact",target=missing[0],text="Explicit offline synthetic private work product.",references=[],detail_keys=[],detail_values=[])
            else: decision.update(action="pass",references=[],detail_keys=[],detail_values=[])
        elif "fact_ids" in fields:
            if "source_units" in context:
                selected=[f["fact_id"] for f in context["source_units"]]
            elif "available_facts" in context:
                pool = context["available_facts"]
                selected = list(pool)
            else:
                selected = [fact["fact_id"] for fact in context["knowledge"]]
            missing = (context.get("stage") == "r4_rebuttal" if os.environ["COURT_CASE_ID"] == "069" else number == 1)
            if self.scenario == "essential_unavailable" or (missing and not self.counts["no_recollection"]):
                selected = []
                self.counts["no_recollection"] += 1
                flags.append("no_recollection")
            decision = {"fact_ids": selected}
            if "text" in fields: decision["text"] = "Authorized source excerpt response."
        elif "items" in fields:
            context = expand_payload(context)
            citation = next(iter(context["allowed_evidence_ids"]))
            decision = {"items": [{"id": item["id"], "score": 0, "evidence": [citation],
                                   "reason": "The cited event is part of this synthetic assessment."}
                                  for item in context["criteria"]], "severe_errors": []}
            if "repair_context" not in context and backend.provider == "packy":
                decision["items"][-1]["evidence"] = ["SYNTHETIC_MISSING_EVENT"]
                flags.append("invalid_citation")
            if "repair_context" in context:
                flags.append("citation_repair")
        self.bodies.append({"model": body["model"], "effort": body.get("reasoning", {}).get("effort"),
                            "flags": flags, "schema": list(key)})
        token = hashlib.sha256(json.dumps([body, len(self.bodies)], sort_keys=True).encode()).hexdigest()
        return {"id": "synthetic-" + token, "model": body["model"], "status": "completed",
                "output_text": json.dumps(decision),
                "usage": {"input_tokens": 9, "output_tokens": 4, "total_tokens": 13}}


def offline_environment():
    sys.addaudithook(forbid_network)
    os.environ.update(PACKY_API_KEY="offline-synthetic-packy", ARK_API_KEY="offline-synthetic-ark",
                      LEGAL_PACKY_TRANSPORT="http")
