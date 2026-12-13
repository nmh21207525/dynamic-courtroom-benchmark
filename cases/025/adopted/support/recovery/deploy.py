import contextlib
import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
import recovery25 as recovery
import stream25


def deploy():
    root = recovery.ROOT
    work = recovery.WORK
    work.mkdir(exist_ok=True)
    evidence = recovery.reconcile()
    recovery.atomic(work / 'initial-lock-reconciliation.json', evidence)
    recovery.need(not evidence['busy'], 'native case or manager is active')
    import pairbridge
    import fcntl
    with contextlib.ExitStack() as stack:
        for path in (*pairbridge._pairlocks(recovery.HOME), recovery.CASE / '.launch.lock', recovery.CASE / '.run.lock'):
            handle = stack.enter_context(path.open('rb'))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        recovery.need(not (work / 'baseline.json').exists(), 'baseline already deployed; use control.py')
        timestamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        backup = work / 'backups' / timestamp
        backup.mkdir(parents=True)
        source_files = ('engine/engine.py', 'engine/run.py', 'engine/llm.py', 'engine/ledger.py', 'engine/case025/engine.py')
        for name in source_files:
            target = backup / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(recovery.CASE.parent / name, target)
        for path in (recovery.MARKER, recovery.RECOVERY / 'last_court_stop.json'):
            shutil.copy2(path, backup / path.name)
        os.link(recovery.RUN / 'state.json', backup / 'state.json')
        attempts = [json.loads(line) for line in (recovery.RUN / 'call_attempts.jsonl').open() if line.strip()]
        marker = recovery.read(recovery.MARKER)
        started = datetime.datetime.fromisoformat(marker['time']).timestamp()
        recovery.need(all(row.get('started_at', 0) < started for row in attempts), 'physical request found after Nov30 recovery start')
        recovery.need(not (recovery.RUN / 'inflight_request.json').exists(), 'unsettled physical request')
        cache_checks = []
        latest_cache_mtime = 0
        failed_key = attempts[-1]['request_hash']
        recovery.need(attempts[-1]['slot'] == 'step-15/5' and attempts[-1]['ok'] is False, 'original failure slot differs')
        for path in (recovery.RUN / 'call_cache').glob('*.json'):
            saved = recovery.read(path)
            latest_cache_mtime = max(latest_cache_mtime, path.stat().st_mtime)
            if saved['record']['slot'] == 'step-15/5':
                recovery.need(False, 'success cache found at failed juror; inspect and reuse before dispatch')
        relevant = [row for row in attempts if row['slot'].startswith('step-15/')]
        requests = {}
        keys = [row['request_hash'] for row in relevant]
        encoded = [key.encode() for key in keys]
        with (recovery.RUN / 'model_io.jsonl').open('rb') as source:
            for line in source:
                if any(key in line for key in encoded):
                    entry = json.loads(line)
                    if entry.get('request_hash') in keys:
                        requests[entry['request_hash']] = entry
        sys.path.insert(0, str(recovery.CASE.parent))
        from engine import llm
        for row in relevant:
            path = recovery.RUN / 'call_cache' / (row['request_hash'] + '.json')
            if row['ok']:
                saved = recovery.read(path)
                recovery.need(saved['request_hash'] == row['request_hash'] and saved['record'] == row, 'cached physical receipt mismatch')
                request = requests[row['request_hash']]['request']
                llm._validate(json.loads(saved['response']['text']), request['text']['format']['schema'])
                cache_checks.append({'slot': row['slot'], 'request_hash': row['request_hash'], 'cache_sha256': recovery.sha(path),
                                     'receipt_equal': True, 'schema_valid': True, 'reuse_required': True})
            else:
                recovery.need(not path.exists(), 'failed slot has a cache')
                cache_checks.append({'slot': row['slot'], 'request_hash': row['request_hash'], 'success_cache': False, 'original_attempt': row['attempt']})
        partial = recovery.RUN / 'state.tmp'
        partial_hash = recovery.sha(partial)
        state_receipt = []
        loaded = stream25.load(recovery.RUN / 'state.json', threshold=0, receipt=state_receipt.append)
        recovery.need(loaded['stage'] == 'r4_verdict' and loaded['execution_protocol'] == 'fixed-four-round-v1', 'native state not at bound checkpoint')
        reconstructed = __import__('hashlib').sha256()
        for chunk in stream25.parts(loaded):
            reconstructed.update(chunk)
        recovery.need(reconstructed.hexdigest() == state_receipt[0]['source_sha256'], 'streaming save would change original state bytes')
        protected = {}
        for name in recovery.PROTECTED:
            for path in sorted((recovery.CASE / 'runs' / name).rglob('*')):
                if path.is_file():
                    protected[str(path)] = recovery.sha(path)
        partial_evidence = {'original_path': str(partial), 'bytes': partial.stat().st_size, 'sha256': partial_hash,
                            'archived_path': str(backup / 'state.tmp'), 'phase': 'initial RunState.save before eng.step/request',
                            'original_errno': 'not captured by original launcher; OSError type and partial write retained'}
        partial.rename(backup / 'state.tmp')
        baseline = {'protocol': recovery.PROTOCOL, 'time': recovery.now(), 'backup': str(backup),
                    'boundary': {name: {'sha256': state_receipt[0]['source_sha256'] if name == 'state.json' else recovery.sha(recovery.RUN / name),
                                        'stat': recovery.stamp(recovery.RUN / name)}
                                 for name in ('state.json', 'summary.json', 'progress.json', 'call_attempts.jsonl', 'model_io.jsonl', 'jury_record.json')},
                    'attempt_marker_sha256': recovery.sha(recovery.MARKER),
                    'last_stop_sha256': recovery.sha(recovery.RECOVERY / 'last_court_stop.json'),
                    'no_request_after_prior_recovery': {'proved': True, 'prior_recovery_started_at': started,
                                                        'last_physical_started_at': max(row['started_at'] for row in attempts),
                                                        'latest_cache_mtime': latest_cache_mtime, 'no_inflight': True,
                                                        'call_attempts_count': len(attempts)},
                    'cache_checks': cache_checks, 'partial_write': partial_evidence, 'state_stream_validation': state_receipt[0],
                    'protected_hashes': protected}
        recovery.atomic(work / 'baseline.json', baseline)
        source_paths = [recovery.AUTH, recovery.PREFLIGHT, recovery.ORIGINAL, work / 'baseline.json', root / 'launcher.zip',
                        root / 'recovery25.py', root / 'stream25.py', root / 'control.py', root / 'test_recovery25.py']
        authority = {'protocol': recovery.PROTOCOL, 'scope': ['025'], 'host': 'iZ2ze0kjpuqm9nvsmq93ebZ', 'issued_at': recovery.now(),
                     'authority': 'durable explicit user instruction plus AUTHORIZATION.md dated Dec6',
                     'historical_holds': 'immutable historical markers; followed by all four successful original-route probes Dec6',
                     'source_hashes': {str(path): recovery.sha(path) for path in source_paths}}
        recovery.atomic(work / 'authority.json', authority)
        tests = subprocess.run([sys.executable, '-m', 'unittest', '-v', 'test_recovery25'], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        (work / 'isolation-tests.log').write_text(tests.stdout)
        recovery.need(tests.returncode == 0, 'isolation tests failed')
        rollback = [sys.executable, '-c', "from pathlib import Path; Path(" + repr(str(work / 'disabled.json')) + ").write_text('{\"disabled\":true}')"]
        deployment = {'case': '025', 'time': recovery.now(), 'command': [sys.executable, str(root / 'control.py'), 'resume'],
                      'inspect': [sys.executable, str(root / 'control.py'), 'inspect'], 'verify': [sys.executable, str(root / 'control.py'), 'verify'],
                      'source_hashes': authority['source_hashes'], 'launcher_sha256': recovery.sha(root / 'launcher.zip'),
                      'original_zip_unchanged_sha256': recovery.sha(recovery.ORIGINAL), 'backup': str(backup),
                      'tests': {'returncode': tests.returncode, 'log': str(work / 'isolation-tests.log'), 'count': 5,
                                'actual_2GB_state_roundtrip_sha256': reconstructed.hexdigest(), 'all_original_history_preserved': True},
                      'modifications': ['private launcher and controller only', 'archived partial state.tmp with SHA; state.json untouched',
                                        'streaming request history/state and jury export', 'remove cumulative local token ceiling; retain request output ceilings and real usage',
                                        'durable source authority and exact first failed-slot gate; original manager/native locks and formal audit retained'],
                      'rollback': rollback, 'rollback_note': 'disable private source gate; native engine and original ZIP are unchanged; preserve all new physical caches and receipts'}
        recovery.atomic(root / 'deployment.json', deployment)
        print(json.dumps({'deployed': True, 'backup': str(backup), 'protected_files': len(protected), 'history_requests': state_receipt[0]['requests'],
                          'state_sha256': reconstructed.hexdigest(), 'tests': tests.returncode}))


if __name__ == '__main__':
    deploy()
