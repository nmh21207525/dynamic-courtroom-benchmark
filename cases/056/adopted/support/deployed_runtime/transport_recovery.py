"""Fresh8 operator-authorized recovery of completed 600-second read timeouts."""
from contextlib import contextmanager
import fcntl
import functools
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from engine import llm
import disconnect_recovery as disconnect

POLICY = 'fresh8-read-timeout-retry-v1-20261209'
VERSION = '269148d3b35de75bd05149f7dc043da2983eff7e92b9c82ed40e2be3c55b3e9f'
EXPERIMENT = 'CourtDec6Fresh8-20261208-formal-v2'
CASES = ('050', '051', '052', '054', '056', '057', '058')
ROOT = None
RETRY_DEADLINE_POLICY = 'fresh8-preserve-retry-deadline-v1-20261210'


def read(path):
    return json.loads(path.read_bytes()) if path.is_file() else {}


def saved_backoff_covers(retry, record):
    """Revalidating old attempts must not rewind or restart a saved backoff."""
    return (retry.get('request_hash') == record.get('request_hash')
            and type(retry.get('attempt')) is int
            and type(record.get('attempt')) is int
            and retry['attempt'] >= record['attempt'])


def rows(path):
    if path.is_file():
        with path.open() as stream:
            for line in stream:
                if line.strip():
                    yield json.loads(line)


@contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def immutable(path, value):
    """Publish a durable complete file exactly once, including across processes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = llm.canonical(value).encode()
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.receipt-')
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            return False
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
        return True
    finally:
        os.unlink(temporary)


def scoped(run):
    run = Path(run).resolve()
    return (ROOT is not None and run.name in ('gpt_r1', 'seed_r1')
            and run.parent.name == 'runs' and run.parents[1].name in CASES
            and run.parents[2] == ROOT / 'cases')


def prefix(run):
    if not scoped(run):
        raise RuntimeError('recovery_outside_fresh8_scope')
    identity = read(run / 'run_config.json')
    if (identity.get('experiment_id'), identity.get('content_fingerprint'), identity.get('case'),
            identity.get('run'), identity.get('mock')) != (EXPERIMENT, VERSION, run.parents[1].name, run.name, False):
        raise RuntimeError('recovery_run_identity_mismatch')
    return '/'.join((EXPERIMENT, VERSION, run.parents[1].name, run.name, ''))


def validate_record(run, record):
    from formal_status import attempt_key
    if not attempt_key(record, prefix(run)) or record.get('provider') not in ('packy', 'ark'):
        raise RuntimeError('recovery_request_identity_mismatch')


def read_timeout(record):
    return (record.get('ok') is False and record.get('usage_unknown') is True
            and record.get('terminal_response') is False
            and record.get('error_code') == 'unknown_dispatch_requires_reconciliation'
            and record.get('request_timeout_seconds') == 600
            and record.get('seconds', 0) >= 600
            and 'read operation timed out' in str(record.get('detail', '')).lower())


def authorized_interruption(record):
    return read_timeout(record) or disconnect.eligible(record)


def validate_saved(run, saved):
    from configure_services import ENDPOINTS
    from formal_status import verify_receipt
    record = saved['record']
    validate_record(run, record)
    if any(saved[k].get('model') != record['model'] for k in ('request', 'original_request')):
        raise RuntimeError('recovery_receipt_model_changed')
    llm.response_model_identity(record['provider'], ENDPOINTS[record['provider']], record['model'], record['reported_model'])
    path = run / 'call_cache' / (record['request_hash'] + '.json')
    if verify_receipt(saved, path, prefix(run)) is None:
        raise RuntimeError('unverified_recovery_receipt')
    for field, body in (('request_hash', 'original_request'), ('physical_request_hash', 'request')):
        expected = {'transport': 'http', 'endpoint': ENDPOINTS[record['provider']],
                    'slot': record['slot'], 'body': saved[body]}
        if hashlib.sha256(llm.canonical(expected).encode()).hexdigest() != record[field]:
            raise RuntimeError('recovery_receipt_body_mismatch')
    schema = saved['original_request'].get('text', {}).get('format', {}).get('schema')
    if schema is not None:
        llm._validate(json.loads(saved['response']['text']), schema)
    return path


def cached(run, request_hash):
    path = run / 'call_cache' / (request_hash + '.json')
    if not path.is_file():
        # A process may have ended after preserving a complete arrival but
        # before publishing its cache link. Recover that reply before sending.
        arrivals = sorted((run / 'receipt_arrivals' / request_hash).glob('*.json'),
                          key=lambda item: (item.stat().st_mtime_ns, item.name))
        if not arrivals:
            return None
        return publish_receipt(run, read(arrivals[0]))
    saved = read(path)
    validate_saved(run, saved)
    return saved


def publish_receipt(run, saved):
    """The first protocol-valid response wins. Every other arrival is archived."""
    cache = validate_saved(run, saved)
    digest = hashlib.sha256(llm.canonical(saved).encode()).hexdigest()
    record = saved['record']
    archive = run / 'receipt_arrivals' / record['request_hash'] / (digest + '.json')
    immutable(archive, saved)
    with locked(run / '.receipt-commit.lock'):
        won = immutable(cache, saved)
        winner = cached(run, record['request_hash'])
        event = {'policy': POLICY, 'request_hash': record['request_hash'], 'attempt': record['attempt'],
                 'response_sha256': digest, 'accepted': won, 'winner_attempt': winner['record']['attempt'],
                 'observed_epoch': time.time()}
        index = run / 'receipt_arrivals.jsonl'
        if not any(row.get('response_sha256') == digest for row in rows(index)):
            llm.append(index, event)
            if not won and winner['response']['raw_id'] != saved['response']['raw_id']:
                llm.append(run / 'duplicate_usage_ledger.jsonl', {**record, 'accepted_for_action': False,
                    'response_id_sha256': hashlib.sha256(saved['response']['raw_id'].encode()).hexdigest(),
                    'policy': POLICY, 'archive': str(archive.relative_to(run))})
        return winner


def record_accepted(run, ledger, saved):
    """Recover an accepted receipt across crashes without charging it twice locally."""
    record = saved['record']
    identity = record['request_hash'], record['attempt']
    with locked(run / '.receipt-ledger.lock'):
        for path in (ledger.path, run / 'call_attempts.jsonl'):
            found = [row for row in rows(path) if (row.get('request_hash'), row.get('attempt')) == identity]
            if not any(row.get('ok') is True for row in found) and not (path == ledger.path and found):
                extra = {'run_id': run.name, 'ts': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} if path == ledger.path else {}
                llm.append(path, {**record, **extra})
        io_path = run / 'model_io.jsonl'
        found = [row for row in rows(io_path) if row.get('request_hash') == identity[0] and row.get('response')]
        if any(row['response'] != saved['response'] for row in found):
            raise RuntimeError('multiple_accepted_responses_for_action')
        if not found:
            llm.append(io_path, {'request_hash': identity[0], 'slot': record['slot'], 'provider': record['provider'],
                                'role': record['role'], 'request': saved['request'], 'original_request': saved['original_request'],
                                'response': saved['response'], 'recovery_policy': POLICY})
    ledger.refresh()
    llm.atomic(run / 'usage.json', {'known_run_tokens': ledger.used, 'known_case_tokens': ledger.case_used,
               'unknown_usage_calls': ledger.unknown_calls,
               'budget_check': 'known_usage_only; failed usage may be unknown'})
    from judge_recovery import record_acceptance
    record_acceptance(run, saved)
    from identity_recovery import record_acceptance as identity_acceptance
    identity_acceptance(run, saved)


def archive_timeout(run, record, settings):
    if disconnect.eligible(record):
        return disconnect.archive(run, record, settings)
    validate_record(run, record)
    destination = run / 'timeout_history' / (record['request_hash'] + '-' + str(record['attempt']) + '.json')
    if not immutable(destination, record) and read(destination) != record:
        raise RuntimeError('timeout_history_changed')
    history = [row for row in rows(run / 'transport_recovery.jsonl')
               if row.get('request_hash') == record['request_hash'] and row.get('attempt') == record['attempt']]
    if not history:
        llm.append(run / 'transport_recovery.jsonl', {'policy': POLICY, 'request_hash': record['request_hash'],
            'physical_request_hash': record['physical_request_hash'], 'attempt': record['attempt'], 'slot': record['slot'],
            'usage_remains_unknown': True, 'duplicate_execution_authorized': True, 'epoch': time.time()})
    retry = read(run / 'retry_state.json')
    if not saved_backoff_covers(retry, record):
        delay = min(settings['retry_max_seconds'], settings['retry_initial_seconds'] * 2 ** min(record['attempt'] - 1, 16))
        llm.atomic(run / 'retry_state.json', {**record, 'retry_kind': 'authorized_read_timeout',
                   'policy': POLICY, 'delay_seconds': delay, 'next_attempt_at': time.time() + delay, 'state_advanced': False})
    marker = run / 'unknown_dispatch.json'
    if marker.is_file() and read(marker) == record:
        marker.unlink()


def prepare_run(run):
    run = Path(run)
    if not scoped(run):
        return
    record = read(run / 'unknown_dispatch.json')
    if not record:
        pending = read(run / 'inflight_request.json')
        if not pending:
            return
        matching = [row for row in rows(run / 'call_attempts.jsonl')
                    if all(row.get(k) == pending.get(k) for k in ('request_hash', 'physical_request_hash', 'attempt'))
                    and authorized_interruption(row)]
        if not matching:
            return
        record = matching[-1]
    validate_record(run, record)
    saved = cached(run, record['request_hash'])
    if saved is not None or authorized_interruption(record):
        archive_timeout(run, record, llm.recovery_settings(ROOT / 'config.json'))
        pending = run / 'inflight_request.json'
        if pending.is_file() and all(read(pending).get(k) == record.get(k)
                for k in ('request_hash', 'physical_request_hash', 'attempt')):
            pending.unlink()


def check_action(run, record, body, wire):
    validate_record(run, record)
    previous = list(rows(run / 'call_attempts.jsonl')) + list(rows(run / 'dispatch_attempts.jsonl'))
    for old in previous:
        if old.get('slot') == record['slot'] and any(old.get(k) != record[k] for k in
                ('request_hash', 'physical_request_hash', 'provider', 'model', 'role')):
            raise RuntimeError('recovery_logical_action_changed')
    plan = {k: record[k] for k in ('slot', 'request_hash', 'physical_request_hash', 'provider', 'model', 'role')}
    plan.update(original_request=body, request=wire, policy=POLICY)
    path = run / 'request_plans' / (record['request_hash'] + '.json')
    if not immutable(path, plan) and read(path) != plan:
        raise RuntimeError('recovery_request_plan_changed')


def next_attempt(run, request_hash):
    previous = [row.get('attempt', 0) for name in ('call_attempts.jsonl', 'dispatch_attempts.jsonl')
                for row in rows(run / name) if row.get('request_hash') == request_hash]
    return max(previous, default=0) + 1


def serialize_call(function, original):
    @functools.wraps(original)
    def call(self, *args, **kwargs):
        run = Path(self.ledger.run_dir)
        if not scoped(run):
            return original(self, *args, **kwargs)
        with locked(run / '.transport-recovery.lock'):
            prefix(run)
            prepare_run(run)
            return function(self, *args, **kwargs)
    return call
