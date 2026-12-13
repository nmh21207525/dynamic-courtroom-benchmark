"""Requeue only authorized truncated-judge stops through the native manager.

No model requests, worker launches, batch-state overwrites or manager restarts.
"""
import fcntl
import json
import os
from pathlib import Path
import shutil
import sys
import time

if __name__ == '__main__':
    sys.path.insert(0, str(Path('/srv/example-project/legal_benchmark/CourtDec6Fresh8/current').resolve()))

import judge_recovery as judge
import transport_recovery as recovery
from engine import llm


def requeue(batch, cid, name):
    path, lock_path, _ = batch.worker_paths(cid, name, False)
    run = batch.run_path(cid, name, False)
    with lock_path.open('a+') as hold:
        try:
            fcntl.flock(hold, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {'case': cid, 'run': name, 'action': 'active_worker_unchanged'}
        worker = recovery.read(path)
        if (worker.get('status') != 'environment_failure' or worker.get('reason') not in judge.ERRORS
                or worker.get('failure_phase') not in ('court', 'grading') or worker.get('mock') is not False
                or worker.get('freeze_version') != recovery.VERSION or batch.owned_process(worker)):
            return None
        with recovery.locked(run / '.transport-recovery.lock'):
            records = list(recovery.rows(run / 'call_attempts.jsonl'))
            if not records:
                return None
            record = records[-1]
            original = judge.original_io(run, record)
            if original is None:
                return None
            try:
                if judge.diagnose(run, record, original, original['original_request'], original['request']) is None:
                    return None
                eligible = recovery.cached(run, record['request_hash']) is not None
                if not eligible:
                    eligible = judge.allow_retry(run, record, original['original_request'], original['request'],
                                                   llm.recovery_settings(recovery.ROOT / 'config.json'))
            except llm.BackendError as error:
                return {'case': cid, 'run': name, 'action': 'no_dispatch', 'reason': error.code}
            if not eligible:
                return None
            archive = recovery.ROOT / 'runtime_state/operator_recovery' / (
                'judge-truncation-' + cid + '-' + name + '-' + str(time.time_ns()))
            archive.mkdir(parents=True)
            for source in (path, run / 'progress.json', run / 'summary.json'):
                if source.is_file():
                    relative = source.relative_to(recovery.ROOT)
                    target = archive / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
            delivery = recovery.ROOT / 'formal_results' / recovery.VERSION / cid
            if delivery.exists():
                shutil.copytree(delivery, archive / 'prior_delivery')
            authorization = {'policy': judge.policy_for(record), 'case': cid, 'run': name,
                'request_hash': record['request_hash'], 'prior_attempt': record['attempt'],
                'epoch': time.time(), 'prior_worker_archive': str(archive),
                'native_resume_status': 'blocked_dependency',
                'status_note': 'Native scheduler prerequisite state permits reevaluation of a previously terminal worker; provider binding has not failed.',
                'manager_pid': batch.read_state().get('manager_pid'), 'model_requests': 0}
            recovery.immutable(archive / 'authorization.json', authorization)
            # Native schedule_task reads this on every cycle, even when its
            # in-memory task was terminal. It then runs unchanged readiness checks.
            batch.atomic(path, {'case_id': cid, 'run_name': name, 'mock': False,
                'freeze_version': recovery.VERSION, 'status': 'blocked_dependency',
                'reason': 'authorized_judge_truncation_recovery', 'phase': 'recovery_authorized',
                'judge_truncation_policy': judge.policy_for(record), 'prior_worker_archive': str(archive),
                'authorized_epoch': authorization['epoch']})
            llm.append(recovery.ROOT / 'runtime_state/judge_truncation_resumptions.jsonl', authorization)
            return {**authorization, 'action': 'native_manager_requeued'}


def main():
    import entry
    root = Path('/srv/example-project/legal_benchmark/CourtDec6Fresh8/current').resolve()
    batch, _ = entry.install(root)
    os.chdir(root)
    os.umask(0o077)
    state = root / 'runtime_state/judge_truncation_recovery'
    state.mkdir(exist_ok=True)
    with (state / 'resume.lock').open('a+') as singleton:
        try:
            fcntl.flock(singleton, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        cycle = 0
        while True:
            cycle += 1
            results = []
            for cid in recovery.CASES:
                for name in batch.RUNS:
                    try:
                        result = requeue(batch, cid, name)
                    except Exception as error:
                        result = {'case': cid, 'run': name, 'action': 'will_recheck',
                                  'reason': type(error).__name__}
                    if result and result['action'] != 'active_worker_unchanged':
                        results.append(result)
            heartbeat = {'policy': judge.POLICY, 'pid': os.getpid(), 'cycle': cycle,
                'epoch': time.time(), 'results': results, 'model_requests': 0, 'worker_launches': 0}
            llm.atomic(state / 'heartbeat.json', heartbeat)
            if results:
                print(json.dumps(heartbeat), flush=True)
            time.sleep(10)


if __name__ == '__main__':
    raise SystemExit(main())
