"""Process-shared provider capacity with bounded additive recovery after throttling."""
from __future__ import annotations

import json
import time
from contextlib import contextmanager

import risk_gate
from .portable_lock import fcntl


MAXIMUM = 2
RECOVERY_SUCCESSES = 4


def _path(provider):
    if provider not in {"packy", "ark", "external"}:
        raise ValueError("unknown_provider")
    return risk_gate.STATE / "provider_capacity" / (provider + ".json")


def _read(path):
    if path.is_file():
        value = json.loads(path.read_text(encoding="utf-8"))
        if type(value.get("limit")) is not int or not 1 <= value["limit"] <= MAXIMUM:
            raise RuntimeError("invalid_provider_capacity_state")
        return value
    return {"limit": MAXIMUM, "cooldown_until": 0, "successes": 0, "maximum": MAXIMUM}


class Capacity:
    def __init__(self, provider):
        self.path = _path(provider)

    def success(self):
        with risk_gate.locked(self.path):
            state = _read(self.path)
            if time.time() < state["cooldown_until"]:
                return
            state["successes"] += 1
            if state["successes"] >= RECOVERY_SUCCESSES:
                state["limit"] = min(MAXIMUM, state["limit"] + 1)
                state["successes"] = 0
            state["updated_epoch"] = time.time()
            risk_gate.atomic(self.path, state)

    def throttle(self, retry_after=None):
        with risk_gate.locked(self.path):
            state = _read(self.path)
            state["limit"] = max(1, state["limit"] // 2)
            state["successes"] = 0
            state["cooldown_until"] = max(state["cooldown_until"], time.time() + max(5, retry_after or 0))
            state["updated_epoch"] = time.time()
            risk_gate.atomic(self.path, state)


@contextmanager
def provider_slot(provider, check):
    capacity = Capacity(provider)
    while True:
        check()
        with risk_gate.locked(capacity.path):
            state = _read(capacity.path)
        remaining = state["cooldown_until"] - time.time()
        if remaining > 0:
            time.sleep(min(0.25, remaining))
            continue
        acquired = None
        from launch_gate import require_shared_capacity
        reserved = require_shared_capacity() or {}
        for index in range(min(state["limit"], reserved.get(provider, state["limit"]))):
            slot = capacity.path.with_name(provider + ".slot-" + str(index) + ".lock")
            stream = slot.open("a+")
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                stream.close()
                continue
            acquired = stream
            break
        if acquired is None:
            time.sleep(0.1)
            continue
        try:
            with risk_gate.locked(capacity.path):
                current = _read(capacity.path)
            if index >= current["limit"] or current["cooldown_until"] > time.time():
                continue
            check()
            yield capacity
        finally:
            fcntl.flock(acquired.fileno(), fcntl.LOCK_UN)
            acquired.close()
        return
