"""Semantic no-progress handling for candidate action opportunities."""
from __future__ import annotations

import hashlib
import json
import copy


class AgentFailureTermination(Exception):
    """The frozen lawyer no-progress condition ended the actual trajectory."""


class EnvironmentNoProgress(RuntimeError):
    """An environment role failed; this is never a lawyer scoring failure."""


class EnvironmentCallbackError(RuntimeError):
    """Invalid service input/reply is outside the candidate-action rejection boundary."""


class OpportunityGuard:
    """Detect repeated identical request/result pairs, not message counts."""
    def __init__(self):
        self.signature = None
        self.repeats = 0
        self.observations = []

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
            self.observations = []
        self.observations.append(copy.deepcopy({"request": request, "result": result}))
        return self.repeats >= 3, signature


def already_failed(court):
    return bool(court.s.get("agent_failure"))


def mark_failure(court, role, signature, *, guard=None):
    # Unchanged legacy callers outside this seven-case policy retain their old path.
    if guard is None:
        if already_failed(court):
            return
        record = {"status": "agent_failure", "reason": "repeated_identical_no_progress_action",
                  "stage": court.stage["stage_id"], "action_signature": signature}
        court.s["agent_failure"] = record
        court.emit("agent_failure", role, record, {role})
        return
    if role != "R_DEFENSE":
        raise EnvironmentNoProgress("repeated_identical_environment_action:" + role)
    if already_failed(court):
        raise AgentFailureTermination("agent_failure_already_recorded")
    if guard is None or guard.repeats != 3 or guard.signature != signature:
        raise RuntimeError("frozen_termination_proof_missing")
    record = {
        "status": "agent_failure",
        "reason": "repeated_identical_no_progress_action",
        "stage": court.stage["stage_id"],
        "action_signature": signature,
        "role": role,
        "round": court.stage["round"],
        "termination_policy": "frozen-three-identical-request-result-pairs-v1",
        "consecutive_pairs": copy.deepcopy(guard.observations),
        "source_event_count_at_termination": len(court.s["events"]) + 1,
    }
    court.s["agent_failure"] = record
    court.emit("agent_failure", role, record, {role})
    raise AgentFailureTermination(record["reason"])


def verified_failure(state, events):
    """Verify a saved terminal prefix, without declaring normal court completion."""
    record = state.get("flags", {}).get("agent_failure")
    if not record or record.get("termination_policy") != "frozen-three-identical-request-result-pairs-v1":
        return None
    extension = state.get("case_extension", {})
    court = extension.get("court_state", {})
    source = court.get("events", [])
    if (record.get("role") != "R_DEFENSE" or court.get("agent_failure") != record
            or court.get("verdict") or not source or not events
            or record.get("stage") != state.get("stage")
            or record.get("round") != state.get("round")
            or record.get("stage") in state.get("completed_stages", [])
            or record.get("source_event_count_at_termination") != len(source)
            or source[-1].get("kind") != "agent_failure"
            or source[-1].get("data") != record
            or events[-1].get("kind") != "agent_failure"
            or events[-1].get("meta", {}).get("result") != record):
        raise RuntimeError("agent_failure_prefix_or_attribution_invalid")
    pairs = record.get("consecutive_pairs", [])
    if len(pairs) != 3:
        raise RuntimeError("agent_failure_consecutive_proof_missing")
    guard = OpportunityGuard()
    for pair in pairs:
        failed, signature = guard.observe(pair["request"], pair["result"])
    if not failed or guard.repeats != 3 or signature != record.get("action_signature"):
        raise RuntimeError("agent_failure_frozen_condition_not_met")
    policy = extension.get("policy_state", {})
    history = policy.get("history", policy.get("response_history", []))
    history = [row for row in history if row.get("role", "R_DEFENSE") == "R_DEFENSE"]
    tail = [{"request": row.get("request", row.get("action")), "result": row["result"]}
            for row in history[-3:]]
    if tail != pairs:
        raise RuntimeError("agent_failure_history_proof_mismatch")
    return {"status": "agent_failure", "normal_court_completed": False,
            "actual_trajectory_complete_to_termination": True,
            "termination_stage": record["stage"], "termination_round": record["round"],
            "termination_event_id": events[-1]["event_id"],
            "reason": record["reason"], "action_signature": signature}
