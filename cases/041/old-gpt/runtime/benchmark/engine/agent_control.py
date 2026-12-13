"""Semantic no-progress handling for candidate action opportunities."""
from __future__ import annotations

import hashlib
import json


class OpportunityGuard:
    """Detect repeated identical request/result pairs, not message counts."""
    def __init__(self):
        self.counts = {}
        self.epoch = None

    def observe(self, request, result, progress=None):
        if self.epoch != progress:
            self.counts.clear()
            self.epoch = progress
        if isinstance(result, dict) and "error" in result:
            request = {"action": request.get("action")}
        value = json.dumps(
            {"request": request, "result": result},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        signature = hashlib.sha256(value.encode("utf-8")).hexdigest()
        self.counts[signature] = self.counts.get(signature, 0) + 1
        return self.counts[signature] >= 3, signature


def already_failed(court):
    return bool(court.s.get("agent_failure"))


def mark_failure(court, role, signature):
    if already_failed(court):
        return
    record = {
        "status": "agent_failure",
        "reason": "repeated_no_progress_at_same_opportunity",
        "stage": court.stage["stage_id"],
        "action_signature": signature,
    }
    court.s["agent_failure"] = record
    court.emit("agent_failure", role, record, {role})
