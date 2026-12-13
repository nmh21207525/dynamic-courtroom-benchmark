import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery


def main():
    sys.path.insert(0, str(recovery.CASE.parent))
    from engine import llm
    baseline = recovery.read(recovery.WORK / 'baseline.json')
    key = '5213c5d092146470d69c97d08b94e8c1a4615db9c68957bd48eebe3c94f53993'
    cache_path = recovery.RUN / 'call_cache' / (key + '.json')
    cache = recovery.read(cache_path)
    record = cache['record']
    recovery.need(cache['request_hash'] == record['request_hash'] == key and record['ok'] is True and
                  record['slot'] == 'step-15/5' and record['attempt'] == 2 and record['role'] == 'R_JUROR_05', 'fresh physical cache does not match bound failed slot')
    recovery.need(record['started_at'] > 1796515200, 'receipt is historical')
    attempts = [json.loads(line) for line in (recovery.RUN / 'call_attempts.jsonl').open() if key in line]
    recovery.need(attempts[-1] == record and attempts[0]['ok'] is False, 'physical attempt chain differs from cache')
    usage = [json.loads(line) for line in (recovery.CASE / 'usage_ledger.jsonl').open() if key in line]
    usage = [entry for entry in usage if entry.get('run_id') == 'gpt_r1' and entry.get('attempt') == 2]
    recovery.need(len(usage) == 1 and {name: value for name, value in usage[0].items() if name not in ('run_id', 'ts')} == record, 'fresh usage receipt differs from physical cache')
    found = []
    with (recovery.RUN / 'model_io.jsonl').open('rb') as source:
        for line in source:
            if key.encode() in line:
                entry = json.loads(line)
                if entry.get('request_hash') == key and 'response' in entry:
                    found.append(entry)
    recovery.need(len(found) == 1 and found[0]['response'] == cache['response'], 'fresh native model I/O differs from cache')
    entry = found[0]
    request_hash = hashlib.sha256(llm.canonical({'transport': record['transport'], 'endpoint': 'https://cf.api.fan/v1', 'slot': record['slot'], 'body': entry['request']}).encode()).hexdigest()
    recovery.need(request_hash == key, 'fresh actual body differs from original failed request hash')
    llm._validate(json.loads(cache['response']['text']), entry['request']['text']['format']['schema'])
    recovery.need(recovery.sha(recovery.MARKER) == baseline['attempt_marker_sha256'], 'original recovery attempt evidence changed')
    proof = {'case': '025', 'time': recovery.now(), 'status': 'new_physical_success_verified', 'slot': record['slot'],
             'request_hash': key, 'attempt': 2, 'started_at': record['started_at'], 'seconds': record['seconds'],
             'cache': str(cache_path), 'cache_sha256': recovery.sha(cache_path), 'physical_receipt': str(recovery.RUN / 'call_attempts.jsonl'),
             'usage_ledger': str(recovery.CASE / 'usage_ledger.jsonl'), 'exact_original_request_hash_verified': True,
             'cache_receipt_io_usage_equal': True, 'schema_valid': True, 'old_marker_unchanged': True,
             'usage': {name: record.get(name) for name in ('input_tokens', 'output_tokens', 'total_tokens', 'usage_unknown')}}
    recovery.atomic(recovery.WORK / 'physical-recovery-proof.json', proof)
    ownership = recovery.reconcile()
    recovery.atomic(recovery.WORK / 'live-lock-reconciliation.json', ownership)
    job = Path(recovery.read(recovery.WORK / '025/latest.json')['job'])
    state = recovery.read(job / 'state.json')
    summary = recovery.read(recovery.RUN / 'summary.json')
    progress = recovery.read(recovery.RUN / 'progress.json')
    court_committed = summary.get('status') == progress.get('status') == 'completed' and summary.get('stage') == progress.get('stage') == 'done'
    if court_committed:
        from engine.journal import Journal
        journal = Journal(recovery.RUN / 'author_events.jsonl')
        recovery.need(journal.verify() and summary['execution_completion']['complete'] and progress['completed_steps'] == 16,
                      'new committed court does not have a complete native journal')
        recovery.atomic(recovery.WORK / 'court-commit-proof.json', {'case': '025', 'run': 'gpt_r1', 'time': recovery.now(), 'status': 'completed',
                        'stage': 'done', 'completed_steps': 16, 'journal_ok': True, 'journal_head': journal.entries[-1]['hash'],
                        'summary_sha256': recovery.sha(recovery.RUN / 'summary.json'), 'progress_sha256': recovery.sha(recovery.RUN / 'progress.json'),
                        'execution_completion': summary['execution_completion']})
    report = recovery.read(recovery.HOME / 'court_246_resume_v1/results/025.json')
    deployment = recovery.read(ROOT / 'deployment.json')
    target = recovery.HOME / 'court-old-watch/diagnostics/025/20261206T124545Z-e0dfb7f8/diagnosis.json'
    completed = recovery.read(recovery.WORK / 'verification.json').get('complete') is True if (recovery.WORK / 'verification.json').exists() else False
    active = any(row['same_process'] and row['path'].endswith('owner.json') for row in ownership['processes'] if str(recovery.WORK) in row['path'])
    diagnosis = {'case': '025', 'status': 'completed' if completed else 'running' if active else 'needs_diagnosis',
                 'hostname': recovery.HOST, 'observed_at': recovery.now(),
                 'cause': 'Nov30 OSError interrupted initial whole-history state serialization before any new request; partial state.tmp and an existing attempt marker prevented safe restart. Original failed juror was a concurrency rejection; no success cache existed for juror 5.',
                 'original_errno': 'not retained by original launcher; offline injected ENOSPC reproduced partial-write behavior without network',
                 'evidence_paths': [str(recovery.WORK / name) for name in ('baseline.json', 'actual-checkpoint-offline.json', 'superseding-recovery.json', 'physical-recovery-proof.json', 'court-commit-proof.json', 'live-lock-reconciliation.json', 'verification.json')] +
                                   [str(job / 'manager.log'), str(job / '025.log'), str(ROOT / 'deployment.json')],
                 'modifications': deployment['modifications'],
                 'tests': {'isolation_tests_passed': 6, 'actual_native_checkpoint_replay': 'four successes reused; exact juror5 hash/attempt reconstructed; zero model calls/native writes',
                           'real_state_bytes': 2097416211, 'real_history_requests': 878, 'byte_exact_roundtrip': True,
                           'protected_files_hashed': len(baseline['protected_hashes']), 'new_physical_success': 'step-15/5 attempt 2; cache, request, schema, usage and physical receipt verified',
                           'verify_incomplete_exit': 4, 'verify_lock_conflict_exit': 75},
                 'current': {'manager_state': state['status'], 'manager_pid': recovery.read(job / 'owner.json')['pid'],
                             'gpt_r1_court': summary['status'], 'gpt_r1_stage': summary['stage'], 'committed_steps': progress['completed_steps'],
                             'formal_valid_scores': report['completed_singles'], 'valid_means': report['completed_means'],
                             'completion_claimed': completed, 'delivery_waiter': str(recovery.WORK / 'delivery-waiter.json')},
                 'rollback': deployment['rollback'],
                 'next_action': 'Detached manager scores only the completed gpt_r1 court with GPT/Seed. Detached verifier runs full provenance/material/native score audit and tests delivery ZIP/SHA; completion requires 8 valid scores and 4 means.' if active else
                                'Inspect manager result and actual native receipts; do not resend the exclusive superseding recovery automatically.'}
    recovery.atomic(target, diagnosis)
    print(json.dumps(diagnosis, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
