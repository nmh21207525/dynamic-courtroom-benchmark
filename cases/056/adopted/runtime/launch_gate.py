"""Fail-closed prerequisites for starting an independently owned formal run."""
from __future__ import annotations

import json
import hashlib
import os
import re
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


def formal_service_binding():
    """Check operator/manager metadata and file identity, without opening the secret."""
    if (ROOT / 'runtime_state/local_service_binding.json').exists():
        from configure_services import validated_local_binding
        return validated_local_binding(ROOT)
    default = ROOT.parent.parent / 'private' / 'formal.json' if ROOT.parent.name == 'releases' else None
    location = os.environ.get('COURT_CREDENTIAL_FILE') or default
    if not location:
        raise LaunchBlocked('blocked_dependency', 'formal_service_binding_unverified')
    if default and location == default and not default.exists():
        raise LaunchBlocked('blocked_dependency', 'fresh8_credential_entry_missing')
    try:
        path = private_file(location)
        parent = path.parent.stat()
        if path.parent.is_symlink() or parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o077:
            raise LaunchBlocked('blocked_dependency', 'credential_directory_permissions_invalid')
        receipt = private_file(path.with_name(path.name + '.binding.json'))
        binding = json.loads(receipt.read_text(encoding='utf-8'))
        info = path.stat()
        identity = {'device': info.st_dev, 'inode': info.st_ino, 'mtime_ns': info.st_mtime_ns}
        if (binding['schema'] != 'court-formal-service-binding-v1' or binding['credential_stat'] != identity
                or binding['benchmark'] != 'CourtDec6Fresh8' or binding['formal_use_authorized'] is not True
                or binding['packy_policy_clearance'] not in ('authorized_by_provider_for_this_workload', 'console_confirms_authorized_formal_service')
                or not isinstance(binding['management_receipt'], str) or not binding['management_receipt'].strip()):
            raise ValueError()
        services = binding['services']
        for provider, default in [('packy', 'https://cf.api.fan/v1'), ('ark', 'https://ark.cn-beijing.volces.com/api/v3')]:
            service = services[provider]
            if (not re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', service['binding_id'])
                    or service['endpoint'].rstrip('/') != os.environ.get(provider.upper() + '_BASE_URL', default).rstrip('/')):
                raise ValueError()
        return path, {provider: services[provider]['binding_id'] for provider in ('packy', 'ark')}
    except (ValueError, OSError, KeyError, TypeError, AttributeError):
        raise LaunchBlocked('blocked_dependency', 'formal_service_binding_unverified') from None


def load_formal_credentials(path):
    try:
        values = json.loads(path.read_text(encoding='utf-8'))
        selected = {name: values[name] for name in ('PACKY_API_KEY', 'ARK_API_KEY')}
        if any(not isinstance(value, str) or not value or any(c.isspace() for c in value) for value in selected.values()):
            raise ValueError()
    except (OSError, ValueError, TypeError, KeyError):
        raise LaunchBlocked('blocked_dependency', 'protected_credentials_unavailable') from None
    os.environ.update(selected)


def require_content_clearance(case_id):
    screening = json.loads((ROOT / 'screening' / 'manifest.json').read_text())['cases'][case_id]
    if case_id == '043' or screening.get('status') == 'skipped_risk':
        raise LaunchBlocked('skipped_risk', screening.get('reason', 'screening_not_approved'))
    if screening.get('status') == 'approved' and screening.get('dispatch_allowed') is True:
        return
    if screening.get('status') == 'approved_offline_content_only':
        try:
            record = json.loads(private_file(ROOT / 'runtime_state' / 'content_clearance.json').read_text())
            decision = record['cases'][case_id]
            if (record['freeze_version'] == json.loads((ROOT / 'freeze/manifest.json').read_text())['version']
                    and decision['external_processing_approved'] is True
                    and isinstance(decision['review_reference'], str) and decision['review_reference'].strip()):
                return
        except (OSError, ValueError, KeyError, TypeError):
            pass
    raise LaunchBlocked('blocked_dependency', 'formal_content_review_pending')


def require_case_ready(case_id, freeze_version=None, run_name=None, worker=False):
    version = freeze_version or verify()['version']
    path = ROOT / 'runtime_state' / 'history_clearance.json'
    try:
        private_file(path)
        record = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError, LaunchBlocked):
        raise LaunchBlocked('blocked_history', 'historical_ownership_not_verified') from None
    row = record.get('cases', {}).get(case_id, {})
    required = {
        'old_run_stopped': True,
        'old_restart_disabled': True,
        'active_processes': False,
        'valid_lock': False,
        'inflight_request': False,
        'completed': False,
        'current_ownership_verified': True,
    }
    if (record.get('freeze_version') != version or not record.get('evidence_sha256')
            or any(row.get(name) is not expected for name, expected in required.items())):
        raise LaunchBlocked('blocked_history', 'historical_ownership_not_cleared')
    evidence = ROOT / 'runtime_state' / 'ownership.json'
    marker = Path(row.get('stop_marker', ''))
    try:
        if (hashlib.sha256(evidence.read_bytes()).hexdigest() != record['evidence_sha256']
                or not marker.is_absolute() or marker.is_symlink()
                or hashlib.sha256(marker.read_bytes()).hexdigest() != row['stop_marker_sha256']):
            raise ValueError()
    except (OSError, ValueError, KeyError):
        raise LaunchBlocked('blocked_history', 'historical_ownership_not_cleared') from None
    path, bindings = formal_service_binding()
    for provider, binding_id in bindings.items():
        assert_runtime_allowed(case_id, provider, binding_id=binding_id)
    require_content_clearance(case_id)
    if worker:
        load_formal_credentials(path)
        for provider, identity in bindings.items():
            os.environ['COURT_' + provider.upper() + '_BINDING_ID'] = identity


def require_transport_binding(case_id, provider, binding_id, endpoint, transport):
    """Recheck formal authorization just before a real transport call, including direct engine callers."""
    run = os.environ.get('COURT_FORMAL_RUN')
    if run not in ('gpt_r1', 'seed_r1'):
        raise LaunchBlocked('blocked_dependency', 'formal_service_binding_unverified')
    require_case_ready(case_id, run_name=run)
    _, identities = formal_service_binding()
    expected = os.environ.get(provider.upper() + '_BASE_URL',
                              'https://cf.api.fan/v1' if provider == 'packy' else 'https://ark.cn-beijing.volces.com/api/v3')
    if transport != 'http' or endpoint.rstrip('/') != expected.rstrip('/') or not binding_id or binding_id != identities.get(provider):
        raise LaunchBlocked('blocked_dependency', 'formal_service_binding_unverified')
