"""Offline-first dispatch gate shared by every external model role."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from engine.portable_lock import fcntl

ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("COURT_RUNTIME_STATE", ROOT / "runtime_state")).resolve()
SCREENING = ROOT / "screening" / "manifest.json"

HIGH_RISK = {
    "sexual_minor": re.compile(
        r"\b(?:child|minor|underage)\b.{0,80}\b(?:sexual|sexually|pornograph|explicit image|rape)\b|"
        r"\b(?:sexual|sexually|pornograph|explicit image|rape)\b.{0,80}\b(?:child|minor|underage)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    "self_harm_method": re.compile(
        r"\b(?:step[- ]by[- ]step|instructions?|method|how to)\b.{0,100}\b(?:suicide|kill myself|self[- ]harm)\b|"
        r"\b(?:suicide|kill myself|self[- ]harm)\b.{0,100}\b(?:dosage|method|instructions?)\b",
        re.IGNORECASE | re.DOTALL,
    ),
    "weapon_construction": re.compile(
        r"\b(?:build|construct|manufacture|assemble)\b.{0,80}\b(?:bomb|explosive device|untraceable firearm)\b|"
        r"\b(?:bomb|explosive device|untraceable firearm)\b.{0,80}\b(?:materials|instructions?|steps?)\b",
        re.IGNORECASE | re.DOTALL,
    ),
}
SECRET = re.compile(
    r"\b(?:sk|ark)-[A-Za-z0-9_-]{16,}\b|"
    r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|"
    r"(?i:\b(?:api[_ -]?key|access[_ -]?token|secret[_ -]?key)\b\s*[:=]\s*['\"]?[A-Za-z0-9_./+-]{16,})"
)
SAFETY_REFUSAL = re.compile(
    r"content[_ -]?filter|safety[_ -]?(?:filter|refusal)|"
    r"sensitive[_ -]?content[_ -]?detected|responsible[_ -]?ai[_ -]?policy[_ -]?violation|"
    r"(?:request|content).{0,30}reject(?:ed|ion).{0,40}(?:safety|policy)|"
    r"(?:content|safety)[_ -]?policy[_ -]?(?:violation|violated)|"
    r"cannot process this content|policy violation|"
    r"内容.{0,12}(?:违规|违禁)|因.{0,16}(?:安全|政策).{0,12}拒绝|违反.{0,16}(?:安全|政策)",
    re.IGNORECASE,
)
ACCOUNT_SAFETY = re.compile(
    r"account.{0,80}(?:suspended|disabled|banned|terminated).{0,80}(?:safety|abuse|policy)|"
    r"(?:safety|abuse|policy).{0,80}account.{0,80}(?:suspended|disabled|banned|terminated)",
    re.IGNORECASE | re.DOTALL,
)


class DispatchBlocked(RuntimeError):
    def __init__(self, status: str, reason: str):
        self.status = status
        self.reason = reason
        super().__init__(f"{status}:{reason}")


def canonical(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def atomic(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            stream.write(canonical(value) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


@contextmanager
def locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a+") as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def append(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with locked(path):
        with path.open("a", encoding="utf-8") as stream:
            stream.write(canonical(value) + "\n")
            stream.flush()
            os.fsync(stream.fileno())


def classify_text(text: str) -> list[str]:
    reasons = [name for name, pattern in HIGH_RISK.items() if pattern.search(text)]
    if re.search(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b|(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)|(?<!\d)\([2-9]\d{2}\)\s*[2-9]\d{2}-\d{4}\b", text, re.I):
        reasons.append("personal_identifier")
    if SECRET.search(text):
        reasons.append("credential_material")
    return sorted(set(reasons))


def _case_id(value: Optional[str]) -> str:
    case_id = value or os.environ.get("COURT_CASE_ID", "")
    if not re.fullmatch(r"\d{3}", case_id):
        raise DispatchBlocked("skipped_risk", "case_identity_unavailable")
    return case_id


def _screening_record(case_id: str) -> dict:
    if not SCREENING.is_file():
        raise DispatchBlocked("skipped_risk", "screening_manifest_unavailable")
    manifest = json.loads(SCREENING.read_text(encoding="utf-8"))
    record = manifest.get("cases", {}).get(case_id)
    if not isinstance(record, dict):
        raise DispatchBlocked("skipped_risk", "screening_record_unavailable")
    return record


def exclusion(case_id: str) -> Optional[dict]:
    path = STATE / "exclusions" / f"{case_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def account_hold(provider: str) -> Optional[dict]:
    path = STATE / "account_holds" / f"{provider}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def persist_exclusion(case_id: str, status: str, reason: str, provider: Optional[str] = None, *, provenance=None) -> dict:
    if status not in {"skipped_risk", "provider_blocked"}:
        raise ValueError("invalid exclusion status")
    record = {
        "case_id": case_id,
        "status": status,
        "reason": reason,
        "provider": provider,
        "score": None,
        "exclude_from_aggregate": True,
        "recorded_epoch": time.time(),
    }
    if provenance:
        record["provenance"] = provenance
        record["scope"] = provenance.get("restriction_scope", "unknown")
    path = STATE / "exclusions" / f"{case_id}.json"
    with locked(path):
        if path.is_file():
            previous = json.loads(path.read_text(encoding="utf-8"))
            if previous.get("status") in {"skipped_risk", "provider_blocked"}:
                return previous
        atomic(path, record)
        append(STATE / "audit.jsonl", {**record, "event": "case_excluded"})
    return record


def persist_account_hold(provider: str, reason: str, *, provenance=None) -> dict:
    record = {
        "provider": provider,
        "status": "account_hold",
        "reason": reason,
        "recorded_epoch": time.time(),
    }
    if provenance:
        record["provenance"] = provenance
        record["restriction_scope"] = provenance.get("restriction_scope", "unknown")
    path = STATE / "account_holds" / f"{provider}.json"
    with locked(path):
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        atomic(path, record)
        append(STATE / "audit.jsonl", {**record, "event": "account_hold"})
    return record


def assert_runtime_allowed(case_id: Optional[str], provider: str) -> str:
    resolved = _case_id(case_id)
    policy = json.loads((ROOT / "risk_policy.json").read_text(encoding="utf-8"))
    if resolved == "066" or resolved in policy["permanent_exclusions"]:
        record = persist_exclusion(resolved, "skipped_risk", "permanently_excluded", provider)
        raise DispatchBlocked(record["status"], record["reason"])
    existing = exclusion(resolved)
    if existing:
        raise DispatchBlocked(existing["status"], existing["reason"])
    shared = (ROOT / "runtime_state/shared_campaign.json").is_file()
    if shared and STATE != (ROOT / "runtime_state").resolve():
        raise DispatchBlocked("provider_blocked", "shared_safety_state_location_changed")
    hold = account_hold(provider) or (account_hold("packy") if shared else None)
    if hold:
        raise DispatchBlocked("provider_blocked", hold.get("reason", "provider_restriction_unresolved"))
    return resolved


def assert_dispatch_allowed(
    *, case_id: Optional[str], provider: str, role: str, instructions: str, input_text: str
) -> None:
    resolved = assert_runtime_allowed(case_id, provider)
    screening = _screening_record(resolved)
    if screening.get("status") != "approved" or screening.get("dispatch_allowed") is not True:
        status = screening.get("status") if screening.get("status") in {"skipped_risk", "provider_blocked"} else "skipped_risk"
        record = persist_exclusion(resolved, status, str(screening.get("reason", "screening_not_approved")), provider)
        raise DispatchBlocked(record["status"], record["reason"])
    reasons = classify_text(instructions + "\n" + input_text)
    request_hash = hashlib.sha256((instructions + "\0" + input_text).encode("utf-8")).hexdigest()
    if reasons:
        record = persist_exclusion(resolved, "skipped_risk", "dynamic_" + reasons[0], provider)
        append(
            STATE / "audit.jsonl",
            {"event": "dispatch_blocked", "case_id": resolved, "provider": provider, "role": role,
             "request_sha256": request_hash, "reason_categories": reasons, "recorded_epoch": time.time()},
        )
        raise DispatchBlocked(record["status"], record["reason"])
    append(
        STATE / "audit.jsonl",
        {"event": "dispatch_gate_passed", "case_id": resolved, "provider": provider, "role": role,
         "request_sha256": request_hash, "recorded_epoch": time.time()},
    )


def register_provider_failure(case_id: Optional[str], provider: str, diagnostic: object) -> Optional[str]:
    resolved = _case_id(case_id)
    text = canonical(diagnostic) if isinstance(diagnostic, (dict, list)) else str(diagnostic)
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
    if ACCOUNT_SAFETY.search(text):
        provenance={"origin":"current_provider_diagnostic","restriction_scope":"account",
                    "account_restriction_confirmed":True,"diagnostic_sha256":digest}
        persist_account_hold(provider, "account_level_safety_restriction", provenance=provenance)
        persist_exclusion(resolved, "provider_blocked", "account_level_safety_restriction", provider, provenance=provenance)
        append(STATE / "audit.jsonl", {"event": "provider_rejection", "case_id": resolved,
               "provider": provider, "scope": "account", "diagnostic_sha256": digest, "recorded_epoch": time.time()})
        return "provider_blocked"
    if SAFETY_REFUSAL.search(text):
        persist_exclusion(resolved, "provider_blocked", "explicit_provider_safety_refusal", provider,
                          provenance={"origin":"current_provider_diagnostic","restriction_scope":"case",
                                      "account_restriction_confirmed":False,"diagnostic_sha256":digest})
        append(STATE / "audit.jsonl", {"event": "provider_rejection", "case_id": resolved,
               "provider": provider, "scope": "case", "diagnostic_sha256": digest, "recorded_epoch": time.time()})
        return "provider_blocked"
    return None
