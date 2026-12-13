"""Semantic no-progress handling for candidate action opportunities."""
from __future__ import annotations

import hashlib
import json


class OpportunityGuard:
    """Detect repeated identical request/result pairs, not message counts."""
    def __init__(self):
        self.signature = None
        self.repeats = 0

    def observe(self, request, result):
        value = json.dumps(
            {"request": request, "result": result},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        signature = hashlib.sha256(value.encode("utf-8")).hexdigest()
        if signature == self.signature:
            self.repeats += 1
        else:
            self.signature = signature
            self.repeats = 1
        return self.repeats >= 3, signature


def already_failed(court):
    return bool(court.s.get("agent_failure"))


def mark_failure(court, role, signature):
    if already_failed(court):
        return
    record = {
        "status": "agent_failure",
        "reason": "repeated_identical_no_progress_action",
        "stage": court.stage["stage_id"],
        "action_signature": signature,
    }
    court.s["agent_failure"] = record
    court.emit("agent_failure", role, record, {role})
