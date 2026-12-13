"""Detached native requeue and fault diagnostics for the persistent policy."""
import fcntl
import json
import os
from pathlib import Path
import sys
import time


def main():
    os.umask(0o077)
    root = Path(sys.argv[1]).resolve(); os.chdir(root)
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(root)]
    folder = root / 'runtime_state/structured_output_watch'; folder.mkdir(exist_ok=True)
    with (folder / 'watch.lock').open('a+') as singleton:
        try:fcntl.flock(singleton, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:return
        import entry
        batch, _ = entry.install(root)
        import transport_recovery as recovery
        import structured_recovery as structured
        import resume_judges
        import launch_gate
        credential, _ = launch_gate.formal_service_binding()
        launch_gate.load_formal_credentials(credential)
        cycle = 0
        while True:
            cycle += 1; results = []; faults = []
            for cid in recovery.CASES:
                for name in batch.RUNS:
                    os.environ['COURT_FORMAL_RUN'] = name
                    os.environ['COURT_CASE_ID'] = cid
                    try:
                        result = resume_judges.requeue(batch, cid, name)
                        if result and result.get('action') != 'active_worker_unchanged':results.append(result)
                        run = batch.run_path(cid, name, False)
                        for kind in ('judge', 'juror', 'structured'):
                            for path in (run / (kind + '_truncation_circuits')).glob('*.json'):
                                diagnostic = recovery.read(path)
                                faults.append({'case':cid, 'run':name, 'reason':diagnostic['reason'],
                                    'request_hash':diagnostic['request_hash'], 'diagnostic_file':str(path),
                                    'action':'automatic_dispatch_stopped_pending_development_investigation'})
                    except Exception as error:
                        results.append({'case':cid, 'run':name, 'action':'will_recheck',
                                        'error_type':type(error).__name__})
            if any(x.get('action') == 'native_manager_requeued' for x in results) and not batch.lock_held(batch.LOCK):
                state = batch.read_state()
                batch.background(False, tuple(state['selected_cases']), state['max_parallel'], True,
                                 tuple(state['selected_runs']))
            heartbeat = {'policy':structured.POLICY, 'experiment_id':recovery.EXPERIMENT,
                'freeze_version':recovery.VERSION, 'pid':os.getpid(), 'cycle':cycle, 'epoch':time.time(),
                'results':results, 'faults':faults, 'post_requests_by_watcher':0}
            batch.atomic(folder / 'heartbeat.json', heartbeat)
            if results or faults:print(json.dumps(heartbeat), flush=True)
            time.sleep(15)


if __name__ == '__main__':
    main()
