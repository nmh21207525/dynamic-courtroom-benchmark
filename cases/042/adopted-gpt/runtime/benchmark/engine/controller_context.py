"""Persist private controller context; legacy migration requires exact evidence."""
import copy
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def restore_tools(engine, case_id):
    key = 'case' + case_id + '_controller_tools_json'
    if key in engine.state.d:
        tools = json.loads(engine.state.d[key])
        if not isinstance(tools, list):
            raise RuntimeError('invalid_persisted_controller_context')
        return tools
    config_path = engine.run_dir / 'run_config.json'
    policy_path = ROOT / 'controller_context_migrations.json'
    policy = json.loads(policy_path.read_bytes()) if policy_path.exists() else {}
    relative = engine.run_dir.resolve().relative_to(ROOT).as_posix()
    migration = policy.get('runs', {}).get(relative)
    if not migration or not config_path.exists() or sha(config_path) != migration['run_config_sha256']:
        if engine.state.d.get('completed_stages'):
            raise RuntimeError('unverified_legacy_controller_context')
        return []
    if sha(engine.state.path) != migration['checkpoint_state_sha256']:
        raise RuntimeError('legacy_controller_checkpoint_mismatch')
    cache = engine.run_dir / 'call_cache' / (migration['request_hash'] + '.json')
    if sha(cache) != migration['cache_sha256']:
        raise RuntimeError('legacy_controller_receipt_mismatch')
    saved = json.loads(cache.read_bytes())
    record = saved['record']
    if (saved['request_hash'] != migration['request_hash'] or record.get('ok') is not True
            or record.get('role') != 'R_DEFENSE' or record.get('slot') != migration['slot']):
        raise RuntimeError('legacy_controller_receipt_identity_mismatch')
    payload = json.loads(saved['original_request']['input'])
    tools = payload['recent_tool_results']
    if not isinstance(tools, list):
        raise RuntimeError('invalid_legacy_controller_context')
    return copy.deepcopy(tools)
