"""Reuse one immutable reply per slot; changed requests never dispatch silently."""
import hashlib
import json
from pathlib import Path


class LogicalRequestConflict(RuntimeError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def request_hash(body, transport, endpoint, slot):
    return hashlib.sha256(canonical(dict(transport=transport, endpoint=endpoint, slot=slot, body=body)).encode()).hexdigest()


def comparable(body):
    result = dict(body)
    if not isinstance(result.get('input'), str):
        raise ValueError('Only a JSON input string has this compatibility rule')
    result['input'] = json.loads(result['input'])
    return canonical(result)


def recorded_request(run, ledger_path, run_id, slot, provider, role, body, transport, endpoint):
    """Return the exact original request, or reject before any new API call."""
    run = Path(run)
    current = request_hash(body, transport, endpoint, slot)
    accepted = set()
    if Path(ledger_path).exists():
        for line in Path(ledger_path).read_text().splitlines():
            if not line.strip():
                continue
            record = json.loads(line)
            if (record.get('ok') is True and record.get('run_id', run_id) == run_id
                    and (record.get('slot'), record.get('provider'), record.get('role')) == (slot, provider, role)):
                accepted.add(record['request_hash'])
    if len(accepted) > 1:
        raise LogicalRequestConflict('logical_slot_has_multiple_accepted_requests')
    if not accepted:
        return body
    previous = next(iter(accepted))
    cache = run / 'call_cache' / (previous + '.json')
    if not cache.is_file():
        raise LogicalRequestConflict('accepted_slot_receipt_missing')
    saved = json.loads(cache.read_bytes())
    original = saved['original_request']
    if (saved.get('request_hash') != previous or saved.get('record', {}).get('ok') is not True
            or request_hash(original, transport, endpoint, slot) != previous):
        raise LogicalRequestConflict('accepted_slot_receipt_mismatch')
    if previous == current:
        return body
    try:
        equal = comparable(body) == comparable(original)
    except (ValueError, TypeError):
        equal = False
    if not equal:
        raise LogicalRequestConflict('logical_request_changed_after_checkpoint')
    alias = dict(slot=slot, provider=provider, role=role,
                 reconstructed_request_hash=current, retained_request_hash=previous,
                 reason='Exact parsed JSON input and all other request fields match; reuse the original encoded request and reply.',
                 new_model_request=False)
    with (run / 'logical_slot_reuse.jsonl').open('a') as stream:
        stream.write(canonical(alias) + '\n')
    return original
