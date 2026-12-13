"""Local, metadata-only fault evidence; no prompts, outputs or network calls."""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from freeze import ROOT
from risk_gate import atomic, locked


def observe(*, case_id, run_name, failure_type, phase, error, source_path,
            freeze_version, recoverability):
    if not re.fullmatch(r"\d{3}", case_id):
        raise ValueError("invalid diagnostic case")
    root = ROOT.resolve()
    try:
        relative = Path(source_path).resolve().relative_to(root).as_posix()
    except ValueError:
        relative = "outside_release"
    exception_type = type(error).__name__
    digest = hashlib.sha256(str(error).encode("utf-8", errors="replace")).hexdigest()
    identity = {"case_id": case_id, "run": run_name, "type": failure_type, "phase": phase,
                "exception_type": exception_type, "error_sha256": digest, "source_path": relative,
                "freeze_version": freeze_version, "recoverability": recoverability}
    key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    destination = root / "runtime_state" / "diagnostics" / case_id / (key + ".json")
    with locked(destination):
        old = json.loads(destination.read_text()) if destination.is_file() else {}
        now = time.time()
        record = {**identity, "diagnostic_id": key, "first_seen_epoch": old.get("first_seen_epoch", now),
                  "last_seen_epoch": now, "observations": old.get("observations", 0) + 1,
                  "diagnostic_path": destination.relative_to(root).as_posix(),
                  "external_requests": 0, "contains_model_text": False}
        atomic(destination, record)
    return record
