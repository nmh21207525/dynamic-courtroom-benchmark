"""Fail-closed prerequisites for starting an independently owned formal run."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import stat
from pathlib import Path

from freeze import ROOT, verify
from risk_gate import assert_runtime_allowed


HISTORY_FLAGS = {
    "old_run_stopped": True, "old_restart_disabled": True, "active_processes": False,
    "valid_lock": False, "inflight_request": False, "completed": False,
    "risk_or_provider_hold": False, "current_ownership_verified": True,
}


class LaunchBlocked(RuntimeError):
    def __init__(self, status, reason):
        self.status = status
        self.reason = reason
        super().__init__(status + ':' + reason)


def private_file(path):
    path = Path(path)
    if path.is_symlink():
        raise LaunchBlocked('blocked_dependency', 'protected_file_is_symlink')
    info = path.stat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise LaunchBlocked('blocked_dependency', 'protected_file_permissions_invalid')
    return path


def load_formal_credentials(include_lawyer=False):
    location = os.environ.get('COURT_CREDENTIAL_FILE')
    if not location:
        raise LaunchBlocked('blocked_dependency', 'protected_credential_file_required')
    if location:
        try:
            path = private_file(location)
            parent = path.parent.stat()
            if path.parent.is_symlink() or parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o077:
                raise LaunchBlocked('blocked_dependency', 'credential_directory_permissions_invalid')
            values = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(values, dict):
                raise ValueError()
            names = ['PACKY_API_KEY', 'ARK_API_KEY']
            if include_lawyer:
                names += ['COURT_LAWYER_API_KEY', 'COURT_LAWYER_MODEL', 'COURT_LAWYER_BASE_URL']
            selected = {name: values.get(name) for name in names}
            if any(not isinstance(value, str) or not value or any(character.isspace() for character in value)
                   for value in selected.values()):
                raise ValueError()
            history = json.loads(Path(__file__).with_name("provider_history.json").read_bytes())
            fingerprint = hashlib.sha256(selected["PACKY_API_KEY"].encode("utf-8")).hexdigest()
            comparison = hashlib.sha256(fingerprint.encode("ascii")).hexdigest()
            if history["active"] and hmac.compare_digest(comparison, history["credential_match_digest"]):
                raise LaunchBlocked("blocked_dependency", "known_shared_packy_credential_on_hold")
            os.environ.update(selected)
        except (OSError, ValueError, TypeError):
            raise LaunchBlocked('blocked_dependency', 'protected_credentials_unavailable') from None
    if any(not os.environ.get(name) for name in ('PACKY_API_KEY', 'ARK_API_KEY')):
        raise LaunchBlocked('blocked_dependency', 'formal_credentials_unavailable')


def require_case_ready(case_id, freeze_version=None):
    for provider in ('packy', 'ark'):
        assert_runtime_allowed(case_id, provider)
    version = freeze_version or verify()['version']
    path = ROOT / 'runtime_state' / 'history_clearance.json'
    try:
        private_file(path)
        record = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError, LaunchBlocked):
        raise LaunchBlocked('blocked_history', 'historical_ownership_not_verified') from None
    row = record.get('cases', {}).get(case_id, {})
    if (record.get('freeze_version') != version or not record.get('evidence_sha256')
            or any(row.get(name) is not expected for name, expected in HISTORY_FLAGS.items())):
        raise LaunchBlocked('blocked_history', 'historical_ownership_not_cleared')
    require_shared_capacity()
    load_formal_credentials()

def require_shared_capacity():
    """The shared campaign must have a current allocation from the account owner."""
    import math
    import time
    if not (ROOT / "runtime_state/shared_campaign.json").is_file():
        return
    try:
        path = private_file(ROOT / "runtime_state/shared_capacity.json")
        record = json.loads(path.read_bytes())
        expires = record["valid_through_epoch"]
        if (not isinstance(expires, (int, float)) or not math.isfinite(expires)
                or time.time() >= expires or record.get("freeze_version") != verify()["version"]
                or len(record.get("evidence_sha256", "")) != 64
                or record.get("other_projects_included") is not True
                or not all(type(record.get("reserved_slots", {}).get(p)) is int and
                           record["reserved_slots"][p] >= 1 for p in ("packy", "ark"))):
            raise ValueError
    except (OSError, KeyError, ValueError, TypeError):
        raise LaunchBlocked("blocked_dependency", "shared_capacity_allocation_unverified") from None
    return record["reserved_slots"]


def require_independent_ready(case_id):
    for provider in ("packy", "ark", "external"):
        assert_runtime_allowed(case_id, provider)
    if (ROOT / "runtime_state/shared_campaign.json").exists():
        raise LaunchBlocked("blocked_dependency", "researcher_runs_require_independent_installation")
    load_formal_credentials(include_lawyer=True)
