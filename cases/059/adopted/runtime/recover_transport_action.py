#!/usr/bin/env python3
"""Recover one saved transport action without running or modifying the court engine."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time


@contextmanager
def registered_worker(worker, previous, event, request_hash, client_freeze):
    """Expose the lock-owning transport helper to the original native inspector."""
    from engine.llm import atomic
    from run_batch import process_identity
    record = {**previous, 'pid': os.getpid(), 'process_identity': process_identity(os.getpid()),
        'status': 'running', 'phase': 'transport_recovery', 'started_epoch': time.time(),
        'reason': 'authorized_transport_recovery', 'request_hash': request_hash,
        'transport_client_freeze': client_freeze, 'peer_recovery_evidence': str(event)}
    stopped = threading.Event()
    def save():
        record['heartbeat_epoch'] = time.time()
        atomic(worker, record)
    def heartbeat():
        while not stopped.wait(5):
            save()
    save()
    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stopped.set()
        thread.join()


def saved_action(run, request_hash):
    from engine import timeout_recovery as recovery
    pending = recovery.read(run / 'unknown_dispatch.json')
    if not pending:
        pending = recovery.read(run / 'transport_recovery/pending_retry.json')
    if not pending:
        pending = recovery.read(run / 'call_cache' / (request_hash + '.json')).get('record', {})
    assert pending.get('request_hash') == request_hash, 'saved_action_identity_mismatch'
    request = recovery.read(run / 'transport_recovery/requests' / (request_hash + '.json'))
    assert request.get('request_hash') == request_hash
    assert all(request.get(k) == pending.get(k) for k in ('model', 'provider', 'role', 'slot'))
    body = request['body']
    encoded = body['input']
    if isinstance(encoded, list):
        assert len(encoded) == 1 and encoded[0]['role'] == 'user'
        assert len(encoded[0]['content']) == 1 and encoded[0]['content'][0]['type'] == 'input_text'
        input_text = encoded[0]['content'][0]['text']
    else:
        assert isinstance(encoded, str)
        input_text = encoded
    fmt = body.get('text', {}).get('format', {})
    if fmt:
        assert fmt.get('type') == 'json_schema' and fmt.get('strict') is True
    return pending, request, input_text, fmt


def execute_saved_action(run, request_hash):
    from engine import llm, timeout_recovery as recovery
    from engine.ledger import Ledger
    pending, request, input_text, fmt = saved_action(run, request_hash)
    body = request['body']
    candidates = []
    for name in ('usage_ledger.jsonl', 'quality_usage_ledger.jsonl'):
        path = run / name
        if path.is_file() and any(json.loads(line).get('request_hash') == request_hash
                for line in path.read_text().splitlines() if line.strip()):
            candidates.append(path)
    assert len(candidates) == 1, 'request_ledger_identity_not_unique'
    ledger = Ledger(candidates[0], None, run_dir=run, case_cap=None)
    context, ordinal = request['slot'].rsplit('/', 1)
    ledger.set_context(context)
    ledger.ordinal = int(ordinal) - 1
    backend = llm.ResponsesBackend(request['provider'], request['model'], body['reasoning']['effort'],
        ledger, max_output_tokens=body['max_output_tokens'], store=body.get('store'), role=request['role'])
    assert backend.timeout == 600 and backend.transport == 'http'
    rebuilt = backend.request_body(body['instructions'], input_text, fmt.get('schema'), fmt.get('name', 'out'))
    assert rebuilt == body, 'request_body_changed'
    identity = {'transport': backend.transport, 'endpoint': backend.base, 'slot': request['slot'], 'body': body}
    assert hashlib.sha256(llm.canonical(identity).encode()).hexdigest() == request_hash, 'logical_action_changed'
    backend.call(body['instructions'], input_text, schema=fmt.get('schema'),
        schema_name=fmt.get('name', 'out'), role=request['role'])
    accepted = recovery.read(run / 'call_cache' / (request_hash + '.json'))
    assert accepted.get('record', {}).get('ok') is True
    return accepted


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, required=True)
    parser.add_argument('--request-hash', required=True)
    args = parser.parse_args()
    run = args.run.resolve()
    source = run.parents[3]
    cid = run.parent.parent.name
    assert run.parent.name == 'runs' and run.parents[2].name == 'cases'
    assert run.name in ('gpt_r1', 'seed_r1')
    os.umask(0o077)
    os.environ.update(COURT_RUNTIME_STATE=str(source / 'runtime_state'), COURT_CASE_ID=cid,
                     LEGAL_PACKY_TRANSPORT='http', LEGAL_RUN_DIR=str(run))
    from engine.portable_lock import fcntl
    from engine import llm, timeout_recovery as recovery
    from freeze import ROOT, verify, digest_file
    from launch_gate import load_formal_credentials
    client = verify()
    original = recovery.read(source / 'freeze/manifest.json')
    config = recovery.read(run / 'run_config.json')
    assert original.get('version') == config['content_fingerprint']
    assert config.get('mock') is False and config.get('transport') == 'http'
    for name, expected in original['files'].items():
        protected = (name.startswith(('cases/', 'scoring/', 'reference/')) or name in
            ('config.json', 'registry.json', 'risk_policy.json', 'engine/engine.py', 'engine/world.py',
             'engine/agent_control.py', 'engine/schemas.py'))
        if protected:
            assert digest_file(source / name) == expected == client['files'].get(name), name
    history = recovery.read(source / 'runtime_state/history_clearance.json')
    assert history.get('freeze_version') == original['version']
    row = history['cases'][cid]
    row = row.get('runs', {}).get(run.name, row)
    assert row.get('current_ownership_verified') is True
    assert recovery.authorized(run)
    assert recovery.authorization(run).get('allow_unknown_peer_disconnect_retry') is True
    load_formal_credentials()
    worker = source / 'runtime_state/workers/formal' / (cid + '-' + run.name + '.json')
    lock = worker.with_suffix('.lock')
    with lock.open('a+') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        old = recovery.read(worker)
        assert old.get('status') == 'environment_failure'
        assert old.get('reason') == 'unknown_dispatch_requires_reconciliation'
        inflight = recovery.read(run / 'inflight_request.json')
        assert not inflight or recovery.complete_raw_exists(run, inflight), 'interrupted_call_without_complete_receipt'
        failure = recovery.read(run / 'unknown_dispatch.json')
        pending = recovery.read(run / 'transport_recovery/pending_retry.json')
        cached = recovery.read(run / 'call_cache' / (args.request_hash + '.json'))
        original_request, _, _, _ = saved_action(run, args.request_hash)
        permitted = (recovery.retry_kind(run, failure) is not None or
            (pending.get('request_hash') == args.request_hash and pending.get('retry_allowed') is True and
             pending.get('retry_kind') in ('authorized_peer_disconnect', 'authorized_read_timeout')) or
            (cached.get('request_hash') == args.request_hash and cached.get('record', {}).get('ok') is True))
        assert permitted, 'transport_action_not_recoverable'
        event = run / 'transport_recovery/peer_recoveries' / (args.request_hash + '-' + str(time.time_ns()))
        event.mkdir(parents=True)
        shutil.copy2(worker, event / 'worker-before.json')
        llm.atomic(event / 'original-action-record.json', original_request)
        proof = {name: digest_file(run / name) for name in ('run_config.json', 'state.json', 'author_events.jsonl')
                 if (run / name).is_file()}
        start = {'request_hash': args.request_hash, 'client_freeze': client['version'],
            'court_freeze': original['version'], 'started_epoch': time.time(), 'pid': os.getpid(),
            'state_before': proof, 'source_provider_capacity_shared': str(source / 'runtime_state/provider_capacity')}
        llm.atomic(event / 'started.json', start)
        try:
            with registered_worker(worker, old, event, args.request_hash, client['version']):
                accepted = execute_saved_action(run, args.request_hash)
        except Exception as error:
            llm.atomic(event / 'failed.json', {**start, 'exception_type': type(error).__name__,
                'error': llm.redact(error), 'ended_epoch': time.time()})
            from run_batch import classify_failure
            status, reason = classify_failure(error)
            llm.atomic(worker, {**old, 'status': status, 'reason': reason,
                'peer_recovery_evidence': str(event), 'ended_epoch': time.time()})
            raise
        assert all(digest_file(run / name) == expected for name, expected in proof.items()), 'court_state_changed'
        completed = {**start, 'accepted_attempt': accepted['record']['attempt'],
            'accepted_cache_sha256': digest_file(run / 'call_cache' / (args.request_hash + '.json')),
            'ended_epoch': time.time(), 'court_state_unchanged': True}
        llm.atomic(event / 'completed.json', completed)
        llm.atomic(worker, {**old, 'status': 'retry_wait', 'reason': 'verified_peer_recovery_receipt_available',
            'peer_recovery_evidence': str(event), 'next_retry_epoch': 0})
        print(json.dumps(completed), flush=True)


if __name__ == '__main__':
    main()
