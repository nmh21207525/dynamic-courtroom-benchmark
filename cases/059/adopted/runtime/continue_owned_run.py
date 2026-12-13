"""Continue one migrated formal run under its original worker lock, never start a manager."""
import argparse
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import threading
import time
import traceback

BASE = Path('/srv/example-project/legal_benchmark/CourtFresh7')
SOURCE_VERSION = '6cc0470bf05d0f64e006ee2d06865303f6716a2211de85997711bb8bf749aa8c'
SOURCE = BASE / 'releases' / SOURCE_VERSION
os.environ['COURT_RUNTIME_STATE'] = str(SOURCE / 'runtime_state')
os.environ['COURT_CREDENTIAL_FILE'] = str(BASE / 'secrets/formal.json')

import run_batch
from engine.portable_lock import fcntl
from engine.run_lineage import verify_run_version
from freeze import ROOT, verify
from risk_gate import atomic


def read(path):
    return json.loads(path.read_text()) if path.is_file() else {}


def verified_overload(case, run_name):
    """Reuse the already frozen, exact complete-503 review; other errors stay held."""
    folder = BASE / 'operator_releases/confirmed-overload-review-v1-9ce692b9f174'
    spec = importlib.util.spec_from_file_location('original_overload_review', folder / 'review_confirmed_overload.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.operator_policy()
    run = ROOT / 'cases' / case / 'runs' / run_name
    attempts = [json.loads(line) for line in (run / 'call_attempts.jsonl').read_text().splitlines() if line.strip()]
    last = attempts[-1]
    raw = run / 'transport_attempts' / (last['request_hash'] + '-' + str(last['attempt']) + '.response.bin')
    module.verify_receipt(last, raw)
    from engine.llm import recovery_settings
    return module.review_due(last, recovery_settings())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', choices=run_batch.CASE_IDS, required=True)
    parser.add_argument('--run', choices=run_batch.RUNS, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    version = verify()['version']
    source_meta = SOURCE / 'runtime_state/workers/formal' / (args.case + '-' + args.run + '.json')
    source_lock = source_meta.with_suffix('.lock')
    new_meta, new_lock, new_log = run_batch.worker_paths(args.case, args.run, False)
    handoff = read(SOURCE / 'cases' / args.case / 'STOP_REQUESTED.json')
    if handoff.get('recovery_freeze') != version:
        raise RuntimeError('original_run_restart_guard_missing')
    run = ROOT / 'cases' / args.case / 'runs' / args.run
    migration = read(run / 'recovery_provenance/migration.json')
    if (migration.get('mode') != 'resume_same_run' or migration.get('recovery_freeze') != version
            or migration.get('source_freeze') != SOURCE_VERSION):
        raise RuntimeError('same_run_migration_missing')
    with source_lock.open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stopped = threading.Event()
        def mirror():
            while not stopped.is_set():
                status = read(new_meta)
                atomic(source_meta, {**status, 'case_id':args.case, 'run_name':args.run, 'mock':False,
                    'freeze_version':SOURCE_VERSION, 'recovery_freeze':version,
                    'pid':os.getpid(), 'process_identity':run_batch.process_identity(os.getpid()),
                    'status':'running', 'phase':'recovery_' + status.get('phase','starting'),
                    'heartbeat_epoch':time.time(), 'log':str(new_log), 'continued_run':str(run)})
                stopped.wait(5)
        thread = threading.Thread(target=mirror, daemon=True)
        thread.start()
        try:
            while True:
                run_batch.worker_main(args.case, args.run, False)
                status = read(new_meta)
                if status.get('status') in run_batch.FORMAL_FINISHED:
                    break
                if status.get('reason') != '503':
                    return 1
                try:due = verified_overload(args.case, args.run)
                except Exception:
                    traceback.print_exc()
                    return 1
                atomic(new_meta,{**status,'status':'retry_wait','phase':'confirmed_overload_backoff',
                                 'next_attempt_at':due})
                while time.time() < due:
                    time.sleep(min(1,due-time.time()))
            case = ROOT / 'cases' / args.case
            finalize_lock = ROOT / 'runtime_state' / (args.case + '-finalize.lock')
            with finalize_lock.open('a+') as stream:
                fcntl.flock(stream,fcntl.LOCK_EX)
                complete = all(read(case / 'runs' / name / 'formal_scores/summary.json').get('status') == 'completed'
                               for name in run_batch.RUNS)
                if complete:
                    from scoring.formal import build_four_scores
                    from deliver import package_case
                    for name in run_batch.RUNS:verify_run_version(case / 'runs' / name,version)
                    build_four_scores(case)
                    early = any(read(case / 'runs' / name / 'summary.json').get('status') == 'agent_failure'
                                for name in run_batch.RUNS)
                    delivery = package_case(args.case,False,conclusion={'status':'agent_failure' if early else 'completed'})
                    print(json.dumps({'formal_delivery':delivery['archive'],'sha256':delivery['archive_sha256']}),flush=True)
            return 0
        finally:
            stopped.set();thread.join()
            atomic(source_meta,{**read(source_meta),'status':'environment_failure','phase':'transferred',
                'reason':'same_run_continued_in_recorded_recovery_freeze', 'ended_epoch':time.time(),
                'heartbeat_epoch':time.time(), 'continuation_status':read(new_meta).get('status')})


if __name__ == '__main__':
    raise SystemExit(main())
