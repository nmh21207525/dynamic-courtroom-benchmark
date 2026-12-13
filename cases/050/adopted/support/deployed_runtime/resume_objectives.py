"""Finish registered-count totals using only already verified scorer receipts."""
import fcntl
import json
import os
from pathlib import Path
import sys
import time


def complete_saved_grades(batch, root, cid, name):
    from scoring import formal
    import objective_registration as repair
    import transport_recovery as recovery
    path, lock, _ = batch.worker_paths(cid, name, False)
    worker = formal.load(path, {})
    run = batch.run_path(cid, name, False)
    if (worker.get('status') != 'grading_failure' or worker.get('reason') != 'formal_grading_incomplete'
            or worker.get('mock') is not False or worker.get('freeze_version') != recovery.VERSION
            or batch.owned_process(worker)):
        return None
    with lock.open('a+') as hold:
        try:
            fcntl.flock(hold, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        if formal.load(path) != worker or batch.owned_process(worker):
            return None
        if any((run / marker).exists() for marker in ('inflight_request.json', 'unknown_dispatch.json')):
            return None
        case = root / 'cases' / cid
        transaction = formal.load(run / 'count_registration_transaction.json')
        if transaction and not (run / 'count_registration_repair.json').exists():
            repair.complete_transaction(run, transaction)
        old = repair.legacy_snapshot(case, run)
        new = formal._snapshot(case, run)
        binding = formal.load(run / 'formal_scores/binding.json')
        snap = new if binding == new['binding'] else old
        for grader in formal.GRADERS:
            accepted, severe, history, proofs, issues, pending = formal._accepted(
                run / 'formal_scores', snap['binding_sha256'], grader, snap)
            if pending or issues or not proofs or set(accepted) != {i['id'] for i in snap['subjective']}:
                return None
        archive = root / 'runtime_state/operator_recovery' / ('objective-' + cid + '-' + name + '-' + str(time.time_ns()))
        archive.mkdir(parents=True)
        (archive / 'original-worker.json').write_bytes(path.read_bytes())
        from engine import llm
        original = llm.scorer
        def forbidden(*args, **kwargs):
            raise RuntimeError('objective_registration_must_not_call_model')
        llm.scorer = forbidden
        try:
            result = formal.grade_formal(case, run)
        finally:
            llm.scorer = original
        if result['status'] != 'completed':
            raise RuntimeError('objective_registration_did_not_complete_totals')
        updated = {**worker, 'status': 'completed', 'court_status': 'completed',
                   'grading_status': 'completed', 'phase': 'finished', 'reason': None,
                   'objective_registration_policy': repair.POLICY, 'metadata_repair_epoch': time.time()}
        batch.atomic(path, updated)
        proof = {'policy': repair.POLICY, 'case': cid, 'run': name, 'epoch': time.time(),
                 'status': 'completed', 'model_requests': 0, 'original_worker_archive': str(archive),
                 'scores': {g: {k: result['graders'][g][k] for k in ('points','possible','percent')}
                            for g in formal.GRADERS}}
        batch.atomic(archive / 'result.json', proof)
        return proof


def main():
    os.umask(0o077)
    root = Path(sys.argv[1]).resolve()
    os.chdir(root)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import entry
    batch, _ = entry.install(root)
    import objective_registration as repair
    folder = root / 'runtime_state/objective_registration'
    folder.mkdir(exist_ok=True)
    with (folder / 'resume.lock').open('a+') as singleton:
        fcntl.flock(singleton, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            results = []
            for cid in repair.COUNTS:
                for name in batch.RUNS:
                    try:
                        result = complete_saved_grades(batch, root, cid, name)
                    except Exception as error:
                        result = {'case': cid, 'run': name, 'status': 'will_recheck',
                                  'error_type': type(error).__name__, 'reason': str(error)[:160]}
                    if result:
                        results.append(result)
            if any(row.get('status') == 'completed' for row in results) and not batch.lock_held(batch.LOCK):
                state = batch.read_state()
                batch.background(False, tuple(state['selected_cases']), 4, True, batch.RUNS)
            record = {'pid': os.getpid(), 'epoch': time.time(), 'policy': repair.POLICY,
                      'results': results, 'model_requests': 0}
            batch.atomic(folder / 'heartbeat.json', record)
            if results:
                print(json.dumps(record), flush=True)
            time.sleep(10)


if __name__ == '__main__':
    main()
