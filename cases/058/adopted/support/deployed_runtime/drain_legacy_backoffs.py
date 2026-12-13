"""Release only old workers proven to be in saved, request-free backoff."""
import fcntl
import json
import os
from pathlib import Path
import signal
import sys
import time


def drain(batch,recovery,target):
    cid,name=target['case'],target['run'];pid=target['pid']
    path,lock_path,_=batch.worker_paths(cid,name,False)
    worker=recovery.read(path)
    if (worker.get('pid')!=pid or batch.process_identity(pid)!=target['identity']
            or not batch.owned_process(worker)):return 'old_worker_finished'
    run=batch.run_path(cid,name,False)
    retry=recovery.read(run/'retry_state.json')
    if retry.get('delay_seconds',0)<1 or retry.get('next_attempt_at',0)-time.time()<1:return 'healthy_or_short_wait_unchanged'
    if any((run/f).exists() for f in ('inflight_request.json','unknown_dispatch.json')):return 'inflight_unchanged'
    cmd=Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
    if b'--worker' not in cmd or cmd[cmd.index(b'--worker')+1:cmd.index(b'--worker')+3]!=[cid.encode(),name.encode()]:
        raise RuntimeError('legacy_worker_identity_changed')
    assert batch.process_identity(pid)==target['identity']
    os.kill(pid,signal.SIGSTOP)
    terminated=False
    try:
        # Recheck after stopping local execution: it cannot start a request in
        # the gap between this observation and termination of the idle worker.
        if any((run/f).exists() for f in ('inflight_request.json','unknown_dispatch.json')):return 'inflight_unchanged'
        if recovery.read(run/'retry_state.json')!=retry or retry['next_attempt_at']-time.time()<1:return 'wait_changed_unchanged'
        attempts=list(recovery.rows(run/'call_attempts.jsonl'))
        if not attempts:return 'no_failure_record_unchanged'
        last=attempts[-1]
        if (last.get('ok') is not False or any(last.get(k)!=retry.get(k) for k in ('request_hash','attempt','slot','physical_request_hash'))):
            return 'different_action_unchanged'
        recovery.validate_record(run,last)
        if recovery.cached(run,last['request_hash']) is not None:return 'arrived_response_unchanged'
        archive=recovery.ROOT/'runtime_state/operator_recovery'/('legacy-backoff-'+cid+'-'+name+'-'+str(time.time_ns()))
        archive.mkdir(parents=True)
        proof={'policy':'fresh8-four-distinct-cases-v2-20261210','case':cid,'run':name,'pid':pid,
            'identity':target['identity'],'epoch':time.time(),'request_hash':retry['request_hash'],
            'prior_attempt':retry['attempt'],'not_before_epoch':retry['next_attempt_at'],
            'inflight_request_absent_after_process_stopped':True,'unknown_dispatch_absent':True,
            'prior_worker':worker,'retry':retry,'last_finished_attempt':last,
            'action':'release_saved_backoff_only','api_requests':0}
        recovery.immutable(archive/'proof.json',proof)
        os.kill(pid,signal.SIGTERM);terminated=True
    finally:
        try:os.kill(pid,signal.SIGCONT)
        except ProcessLookupError:pass
    if not terminated:return 'unchanged'
    deadline=time.monotonic()+10
    while batch.lock_held(lock_path) and time.monotonic()<deadline:time.sleep(.1)
    with lock_path.open('a+') as hold:
        try:fcntl.flock(hold,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return 'native_manager_already_recovered'
        current=recovery.read(path)
        if current.get('pid')!=pid or batch.owned_process(current):return 'native_manager_already_recovered'
        batch.atomic(path,{'case_id':cid,'run_name':name,'mock':False,'freeze_version':recovery.VERSION,
            'status':'blocked_dependency','reason':'authorized_transport_backoff','phase':'retry_wait',
            'prior_worker_archive':str(archive),'authorized_epoch':time.time()})
    recovery.llm.append(recovery.ROOT/'runtime_state/legacy_backoff_releases.jsonl',
        {k:v for k,v in proof.items() if k not in ('prior_worker','retry','last_finished_attempt')})
    return 'backoff_slot_released'


def main():
    os.umask(0o077);root=Path(sys.argv[1]).resolve();os.chdir(root)
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import entry
    batch,_=entry.install(root)
    import transport_recovery as recovery
    folder=root/'runtime_state/distinct_case_scheduler';folder.mkdir(exist_ok=True)
    targets=recovery.read(folder/'legacy_workers.json')['workers']
    with (folder/'drain.lock').open('a+') as singleton:
        fcntl.flock(singleton,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            results=[]
            for target in targets:
                try:action=drain(batch,recovery,target)
                except Exception as error:action='recheck_'+type(error).__name__
                results.append({'case':target['case'],'run':target['run'],'pid':target['pid'],'action':action})
            batch.atomic(folder/'drain-heartbeat.json',{'epoch':time.time(),'pid':os.getpid(),'results':results})
            for row in results:
                if row['action']=='backoff_slot_released':print(json.dumps(row),flush=True)
            if all(x['action'] in ('old_worker_finished','native_manager_already_recovered','backoff_slot_released') for x in results):return
            time.sleep(1)


if __name__=='__main__':main()
