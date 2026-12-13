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
FROZEN_ACCOUNT_HOLDS = ROOT / "risk_state" / "account_exclusions"
AUDITED_TOKEN_RECORD = "5de7c0b74f0a306889b17ff306cd0213408a1d682658212ffcf83963dd49c6f7"
MIRRORED_RELEASE = "10507607347be46dcbe6f1bb6a0c2f0a459bd0fbc22c8aebd34e3da02d2b851a"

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
    r"content[_ -]?(?:filter|policy)|safety[_ -]?(?:filter|policy|refusal)|moderation|"
    r"sensitive[_ -]?content|responsible[_ -]?ai|"
    r"request was rejected for safety|cannot process this content|policy violation|"
    r"内容审核|安全策略|违反.{0,16}(?:安全|政策)",
    re.IGNORECASE,
)
ACCOUNT_SAFETY = re.compile(
    r"\baccount(?:[ _-]+(?:has|been|is|was|permanently|temporarily|safety|access))*[ _-]+(?:suspended|disabled|banned|terminated|restricted)\b|"
    r"(?:账户|账号)(?:因.{0,32}?)?(?:已被|已|被)?(?:封禁|禁用|暂停|停用)",
    re.IGNORECASE | re.DOTALL,
)
TOKEN_DISABLED = re.compile(r"\b(?:token|api[ _-]?key|credential)(?:[ _-]+(?:has|been|is|was|permanently|temporarily))*[ _-]+(?:disabled|suspended|revoked|banned|deactivated)\b|"
                            r"(?:令牌|密钥)(?:因.{0,32}?)?(?:已被|已|被)?(?:停用|禁用|撤销)", re.I)
AUTH_FAILURE = re.compile(r"\binvalid[ _-](?:api[ _-]key|token|credential)s?\b|\bauthentication[ _-](?:failed|error)\b", re.I)
EXPLICIT_CASE_REFUSAL = re.compile(r"content[_ -]filter|safety[_ -]refusal|sensitive[_ -]?content|content_policy_violation|request.{0,40}(?:rejected|blocked).{0,40}(?:safety|content)|内容审核拒绝", re.I)
INDEPENDENT_CASE_REFUSAL = re.compile(r"\b(?:this|the|your) request (?:has been |was |is )?(?:rejected|blocked|refused) (?:for|by|due to) (?:the |a )?(?:safety|content|moderation)|(?:本次|该)请求.{0,12}(?:内容审核|安全策略).{0,12}(?:拒绝|拦截)", re.I)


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


def _locations(root=None):
    release = Path(root).resolve() if root is not None else ROOT
    current = (release, STATE if root is None else release / "runtime_state",
               FROZEN_ACCOUNT_HOLDS if root is None else release / "risk_state/account_exclusions")
    yield current
    if release.parent.name == "releases" and re.fullmatch(r"[a-f0-9]{64}", release.name):
        for older in sorted(release.parent.iterdir()):
            if older != release and re.fullmatch(r"[a-f0-9]{64}", older.name) and older.is_dir() and not older.is_symlink():
                yield older, older / "runtime_state", older / "risk_state/account_exclusions"


def exclusion(case_id: str, *, root=None) -> Optional[dict]:
    for _, state, _ in _locations(root):
        path = state / "exclusions" / f"{_case_id(case_id)}.json"
        if path.is_file():
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, UnicodeError):
                record = {}
            if (not isinstance(record,dict) or record.get("status") not in {"skipped_risk", "provider_blocked"}
                    or not isinstance(record.get("reason"),str)):
                return {"status": "blocked_dependency", "reason": "unclassified_prior_case_hold"}
            return record
    return None


def account_hold(provider: str, *, root=None) -> Optional[dict]:
    if provider not in {"packy", "ark"}:
        raise ValueError("unregistered_provider")
    unclassified = None
    for release, state, frozen in _locations(root):
        for parent in (frozen, state / "account_holds"):
            path = parent / f"{provider}.json"
            if path.is_file():
                raw = path.read_bytes()
                audited_location = parent == frozen or (release.name == MIRRORED_RELEASE and state == release / "runtime_state")
                if provider == "packy" and audited_location and hashlib.sha256(raw).hexdigest() == AUDITED_TOKEN_RECORD:
                    continue
                try:
                    record = json.loads(raw)
                except (ValueError, UnicodeError):
                    record = {}
                if (isinstance(record,dict) and record.get("provider") == provider and record.get("scope")=="account"
                        and record.get("reason") == "account_level_safety_restriction" and record.get("diagnostic_sha256")):
                    return record
                unclassified = {"status": "blocked_dependency", "reason": "unclassified_prior_provider_hold"}
    return unclassified


def _binding_ref(binding_id):
    if not isinstance(binding_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,191}", binding_id):
        return "unresolved"
    return hashlib.sha256(binding_id.encode("ascii")).hexdigest()


def credential_hold(provider, binding_id=None, *, root=None):
    binding = _binding_ref(binding_id)
    for _, state, _ in _locations(root):
        directory = state / "credential_holds" / provider
        for path in sorted(directory.glob("*.json")) if directory.is_dir() else ():
            if binding != "unresolved" and path.stem not in {"unresolved", binding}:
                continue
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, UnicodeError):
                record = {}
            reason = record.get("reason") if isinstance(record,dict) else None
            if reason not in {"provider_token_disabled", "provider_authentication_failed"}:
                reason = "unclassified_prior_credential_hold"
            return {"status": "blocked_dependency", "reason": reason}
    return None


def effective_hold(case_id, provider, *, root=None, binding_id=None):
    existing = exclusion(case_id, root=root)
    if existing:
        return existing
    hold = account_hold(provider, root=root)
    if hold:
        if hold.get("status") == "blocked_dependency":
            return hold
        return {"status": "provider_blocked", "reason": "provider_account_hold"}
    return credential_hold(provider, binding_id, root=root)


def persist_exclusion(case_id: str, status: str, reason: str, provider: Optional[str] = None) -> dict:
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
    path = STATE / "exclusions" / f"{case_id}.json"
    with locked(path):
        if path.is_file():
            previous = json.loads(path.read_text(encoding="utf-8"))
            if previous.get("status") in {"skipped_risk", "provider_blocked"}:
                return previous
        atomic(path, record)
        append(STATE / "audit.jsonl", {**record, "event": "case_excluded"})
    return record


def persist_account_hold(provider: str, reason: str, *, evidence=None) -> dict:
    record = {
        "provider": provider,
        "status": "account_hold",
        "reason": reason,
        "recorded_epoch": time.time(),
        **(evidence or {}),
    }
    path = STATE / "account_holds" / f"{provider}.json"
    with locked(path):
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
        atomic(path, record)
        append(STATE / "audit.jsonl", {**record, "event": "account_hold"})
    return record


def assert_runtime_allowed(case_id: Optional[str], provider: str, *, binding_id=None) -> str:
    resolved = _case_id(case_id)
    hold = effective_hold(resolved, provider, binding_id=binding_id)
    if hold:
        raise DispatchBlocked(hold["status"], hold["reason"])
    return resolved


def assert_dispatch_allowed(
    *, case_id: Optional[str], provider: str, role: str, instructions: str, input_text: str, binding_id=None
) -> None:
    resolved = assert_runtime_allowed(case_id, provider, binding_id=binding_id)
    screening = _screening_record(resolved)
    if resolved != "043" and screening.get("status") == "approved_offline_content_only":
        from launch_gate import require_content_clearance
        require_content_clearance(resolved)
    elif resolved == "043" or screening.get("status") != "approved" or screening.get("dispatch_allowed") is not True:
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


def register_provider_failure(case_id: Optional[str], provider: str, diagnostic: object, *, binding_id=None) -> Optional[str]:
    resolved = _case_id(case_id)
    text = canonical(diagnostic) if isinstance(diagnostic, (dict, list)) else str(diagnostic)
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
    account_denial = ACCOUNT_SAFETY.search(text) and re.search(r'safety|abuse|policy|违规|安全|政策', text,re.I)
    if account_denial:
        persist_account_hold(provider, "account_level_safety_restriction",
                             evidence={"scope":"account","diagnostic_sha256":digest,"first_case_id":resolved})
        append(STATE / "audit.jsonl", {"event": "provider_rejection", "case_id": resolved,
               "provider": provider, "scope": "account", "diagnostic_sha256": digest, "recorded_epoch": time.time()})
    token_denial = TOKEN_DISABLED.search(text)
    authenticated_request_failed = (isinstance(diagnostic, dict) and str(diagnostic.get("http_status")) == "401") or AUTH_FAILURE.search(text)
    if token_denial or (authenticated_request_failed and not EXPLICIT_CASE_REFUSAL.search(text)):
        reason = "provider_token_disabled" if token_denial else "provider_authentication_failed"
        binding = _binding_ref(binding_id)
        path = STATE / "credential_holds" / provider / (binding + ".json")
        record = {"status": "blocked_dependency", "reason": reason, "scope": "credential",
                  "provider": provider, "binding_ref": binding, "first_case_id": resolved,
                  "diagnostic_sha256": digest, "recorded_epoch": time.time()}
        with locked(path):
            if not path.exists():
                atomic(path, record)
        append(STATE / "audit.jsonl", {**record, "event": "credential_rejection", "case_id": resolved})
    else:
        reason = None
    if INDEPENDENT_CASE_REFUSAL.search(text) or (not token_denial and not account_denial
            and reason is None and SAFETY_REFUSAL.search(text)):
        persist_exclusion(resolved, "provider_blocked", "explicit_provider_safety_refusal", provider)
        append(STATE / "audit.jsonl", {"event": "provider_rejection", "case_id": resolved,
               "provider": provider, "scope": "case", "diagnostic_sha256": digest, "recorded_epoch": time.time()})
        return "provider_blocked"
    return "provider_blocked" if account_denial else "blocked_dependency" if reason is not None else None
