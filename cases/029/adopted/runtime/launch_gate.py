"""Fail-closed prerequisites for starting an independently owned formal run."""
from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path

from freeze import ROOT, verify
from risk_gate import assert_runtime_allowed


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


def load_formal_credentials():
    location = os.environ.get('COURT_CREDENTIAL_FILE')
    if location:
        try:
            path = private_file(location)
            parent = path.parent.stat()
            if path.parent.is_symlink() or parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o077:
                raise LaunchBlocked('blocked_dependency', 'credential_directory_permissions_invalid')
            values = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(values, dict):
                raise ValueError()
            selected = {name: values.get(name) for name in ('PACKY_API_KEY', 'ARK_API_KEY')}
            if any(not isinstance(value, str) or not value or any(character.isspace() for character in value)
                   for value in selected.values()):
                raise ValueError()
            os.environ.update(selected)
        except (OSError, ValueError, TypeError):
            raise LaunchBlocked('blocked_dependency', 'protected_credentials_unavailable') from None
    if any(not os.environ.get(name) for name in ('PACKY_API_KEY', 'ARK_API_KEY')):
        raise LaunchBlocked('blocked_dependency', 'formal_credentials_unavailable')


def require_case_ready(case_id, freeze_version=None, run_name=None):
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
    if run_name is not None and run_name not in ('gpt_r1', 'seed_r1'):
        raise LaunchBlocked('blocked_history', 'invalid_run_identity')
    if run_name is not None and 'runs' in row:
        row = row['runs'].get(run_name, {})
        try:
            evidence = private_file(row['evidence_path'])
            evidence_valid = hashlib.sha256(evidence.read_bytes()).hexdigest() == row['evidence_sha256']
        except (KeyError, OSError, TypeError, LaunchBlocked):
            evidence_valid = False
        if not evidence_valid or row.get('state_isolated') is not True or row.get('cache_isolated') is not True:
            raise LaunchBlocked('blocked_history', 'run_ownership_not_verified')
    required = {
        'old_run_stopped': True,
        'old_restart_disabled': True,
        'active_processes': False,
        'valid_lock': False,
        'inflight_request': False,
        'completed': False,
        'risk_or_provider_hold': False,
        'current_ownership_verified': True,
    }
    if (record.get('freeze_version') != version or not record.get('evidence_sha256')
            or any(row.get(name) is not expected for name, expected in required.items())):
        raise LaunchBlocked('blocked_history', 'historical_ownership_not_cleared')
    load_formal_credentials()
