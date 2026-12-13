"""Authorized transport retries and immutable, single-winner response receipts."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import time
import uuid

from .portable_lock import fcntl

POLICY_PATH = Path(__file__).resolve().parents[1] / 'transport_recovery_policy.json'
POLICY = json.loads(POLICY_PATH.read_text())
POLICY_SHA256 = hashlib.sha256(POLICY_PATH.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes()) if path.is_file() else {}


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def immutable(path, value):
    """An atomic create-if-absent, durable before any state transition."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = canonical(value)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('xb') as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
            directory = os.open(path.parent, os.O_RDONLY)
            try: os.fsync(directory)
            finally: os.close(directory)
            return True
        except FileExistsError:
            return False
    finally:
        temporary.unlink(missing_ok=True)


def authorization(run):
    specific = Path(run) / 'transport_recovery/authorizations' / (POLICY_SHA256 + '.json')
    return read(specific if specific.is_file() else Path(run) / 'transport_recovery/authorization.json')


def authorized(run):
    auth = authorization(run)
    return (auth.get('policy_sha256') == POLICY_SHA256 and auth.get('allow_unknown_read_timeout_retry') is True
            and auth.get('run_name') == Path(run).name
            and auth.get('case_id') == Path(run).parent.parent.name)


def retry_kind(run, record):
    timing = record.get('transport_timing', {})
    elapsed = timing.get('elapsed_seconds', record.get('seconds', 0))
    detail = str(record.get('detail', '')).lower()
    common = (authorized(run) and record.get('ok') is False
            and record.get('transport') == 'http' and record.get('dispatch_attempted') is True
            and record.get('request_timeout_seconds') == 600
            and record.get('error_code') == 'unknown_dispatch_requires_reconciliation'
            and record.get('request_state_advanced') is False)
    if not common:
        return None
    if elapsed >= 600 and ('read operation timed out' in detail or 'total http request deadline exceeded' in detail):
        return 'authorized_read_timeout'
    auth = authorization(run)
    kind = record.get('exception_type')
    peer_reset = (kind in ('URLError', 'ConnectionResetError') and 'connection reset by peer' in detail)
    peer_close = kind in ('RemoteDisconnected', 'IncompleteRead')
    if auth.get('allow_unknown_peer_disconnect_retry') is True and (peer_reset or peer_close):
        return 'authorized_peer_disconnect'
    return None


def eligible(run, record):
    return retry_kind(run, record) is not None


def complete_raw_exists(run, record):
    if not authorized(run):return False
    path=Path(run)/'transport_attempts'/(str(record.get('request_hash'))+'-'+str(record.get('attempt'))+'.json')
    timing=read(path);raw=path.with_suffix('.response.bin')
    return (timing.get('http_status')==200 and raw.is_file() and
            hashlib.sha256(raw.read_bytes()).hexdigest()==timing.get('response_body_sha256'))


@contextmanager
def dispatch_lock(run):
    path = Path(run) / 'transport_recovery/dispatch.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+') as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        yield


def append_once(path, record, key):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+', encoding='utf-8') as stream:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        stream.seek(0)
        if any(key(json.loads(line)) == key(record) for line in stream if line.strip()):
            return
        stream.seek(0, os.SEEK_END)
        stream.write(canonical(record).decode() + '\n'); stream.flush(); os.fsync(stream.fileno())


def archive_marker(run, name, reason):
    path = Path(run) / name
    if not path.is_file():
        return
    raw = path.read_bytes(); record = json.loads(raw)
    h = hashlib.sha256(raw).hexdigest()
    dest = Path(run) / 'transport_recovery/prior_markers' / (name + '-' + h + '.json')
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        with dest.open('xb') as stream:
            stream.write(raw); stream.flush(); os.fsync(stream.fileno())
    assert dest.read_bytes() == raw
    append_once(Path(run)/'transport_recovery/events.jsonl',
        {'event': reason, 'marker': name, 'marker_sha256': h, 'request_hash': record.get('request_hash'),
         'attempt': record.get('attempt'), 'recorded_epoch': time.time(), 'policy': POLICY['version']},
        lambda x: (x['event'], x['marker_sha256']))
    path.unlink()


def prepare_resume(run, ledger):
    """Keep unknown history, but release the active marker only with exact authorization."""
    run = Path(run)
    marker = run/'unknown_dispatch.json'
    inflight=read(run/'inflight_request.json')
    if not marker.exists() and inflight and complete_raw_exists(run,inflight):
        from .llm import atomic
        record={**inflight,'ok':False,'transport':'http','error_code':'interrupted_request',
                'usage_unknown':True,'input_tokens':None,'output_tokens':None,'total_tokens':None,
                'detail':'Complete raw response exists; validate it before any possible new dispatch.'}
        ledger.add(**record)
        append_once(run/'call_attempts.jsonl',record,lambda x:(x.get('request_hash'),x.get('attempt'),x.get('ok')))
        atomic(marker,record)
    if marker.is_file():
        record = read(marker); h = record.get('request_hash', '')
        cache = read(run/'call_cache'/(h+'.json'))
        if cache.get('request_hash') == h and cache.get('record', {}).get('ok') is True:
            ledger.add(**cache['record'])
            archive_marker(run, 'unknown_dispatch.json', 'original_complete_response_reused')
        elif eligible(run, record) or complete_raw_exists(run,record):
            pending = run/'transport_recovery/pending_retry.json'
            old = read(pending)
            if old and old.get('request_hash') != h:
                raise RuntimeError('different_uncommitted_logical_action')
            from .llm import atomic
            atomic(pending, {'request_hash': h, 'previous_attempt': record['attempt'],
                            'slot': record['slot'], 'provider': record['provider'], 'model': record['model'],
                            'role': record['role'], 'possible_duplicate_provider_execution': True,
                            'retry_allowed':eligible(run,record),
                            'retry_kind':retry_kind(run,record),
                            'policy': POLICY['version']})
            archive_marker(run, 'unknown_dispatch.json', 'authorized_retry_outcome_still_unknown')
        else:
            return False
        inflight = read(run/'inflight_request.json')
        if inflight and inflight.get('request_hash') == h:
            archive_marker(run, 'inflight_request.json', 'original_attempt_preserved')
        return True
    return False


def blocks_dispatch(run):
    for marker in Path(run).rglob('unknown_dispatch.json'):
        record = read(marker)
        cache = read(marker.parent/'call_cache'/(str(record.get('request_hash', ''))+'.json'))
        if cache.get('record', {}).get('ok') is True and cache.get('request_hash') == record.get('request_hash'):
            continue
        if not eligible(marker.parent, record) and not complete_raw_exists(marker.parent,record):
            return True
    return False


def bind_request(run, request_hash, body, identity):
    run = Path(run)
    pending = read(run/'transport_recovery/pending_retry.json')
    if pending and (pending['request_hash'] != request_hash or
                    any(pending.get(k) != identity.get(k) for k in ('slot', 'provider', 'model', 'role'))):
        raise RuntimeError('retry_logical_action_changed')
    if pending and pending.get('retry_allowed') is False:
        raise RuntimeError('saved_response_did_not_validate_no_retry_authorization')
    record = {'request_hash': request_hash, 'body': body, **identity}
    path = run/'transport_recovery/requests'/(request_hash+'.json')
    immutable(path, record)
    if read(path) != record:
        raise RuntimeError('logical_request_changed')


def commit_response(run, ledger, body, response, record):
    """CAS selects one response. All valid other attempts retain their usage and raw reply."""
    run = Path(run); h = record['request_hash']
    cache = run/'call_cache'/(h+'.json')
    saved = {'request_hash': h, 'response': response, 'record': record}
    won = immutable(cache, saved)
    winner = read(cache)
    if winner.get('request_hash') != h or winner.get('record', {}).get('ok') is not True:
        raise RuntimeError('cache_mismatch')
    if not won and winner != saved:
        late = {**saved, 'arrival_epoch': time.time(), 'winning_attempt': winner['record']['attempt'],
                'disposition': 'archive_only_no_state_or_score_change'}
        immutable(run/'transport_recovery/late_responses'/(h+'-'+str(record['attempt'])+'-'+
                  hashlib.sha256(canonical(response)).hexdigest()+'.json'), late)
        if record['attempt'] != winner['record']['attempt']:
            late_record={**record, 'ok': False, 'record_kind': 'late_response',
                         'resolves_unknown_attempt': True, 'state_advanced': False}
            ledger.add(**late_record)
            append_once(run/'call_attempts.jsonl',late_record,
                        lambda x:(x.get('request_hash'),x.get('attempt'),x.get('record_kind')))
    accepted = winner['record']
    ledger.add(**accepted)
    append_once(run/'call_attempts.jsonl', accepted,
                lambda x: (x.get('request_hash'), x.get('attempt'), x.get('ok'), x.get('record_kind')))
    append_once(run/'model_io.jsonl', {'request_hash': h, 'slot': accepted['slot'],
        'provider': accepted['provider'], 'role': accepted['role'], 'request': body, 'response': winner['response']},
        lambda x: (x.get('request_hash'), 'response' in x))
    pending = read(run/'transport_recovery/pending_retry.json')
    if pending and pending['request_hash'] == h:
        archive_marker(run, 'transport_recovery/pending_retry.json', 'logical_action_response_committed')
    return winner
