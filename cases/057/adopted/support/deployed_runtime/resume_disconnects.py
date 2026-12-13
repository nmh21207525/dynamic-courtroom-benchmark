"""Restore authorized early-disconnect stops through the unchanged native scheduler."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import sys
import time


def requeue(batch,recovery,disconnect,cid,name):
    if cid not in recovery.CASES or name not in batch.RUNS:raise ValueError('outside_disconnect_scope')
    path,lock_path,_=batch.worker_paths(cid,name,False)
    worker=recovery.read(path)
    if (worker.get('status')!='reconciliation_required' or worker.get('reason')!='unknown_dispatch_requires_reconciliation'
            or worker.get('mock') is not False or worker.get('freeze_version')!=recovery.VERSION
            or batch.owned_process(worker)):return None
    run=batch.run_path(cid,name,False)
    with lock_path.open('a+') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return None
        with recovery.locked(run/'.transport-recovery.lock'):
            if recovery.read(path)!=worker or batch.owned_process(worker):return None
            records=list(recovery.rows(run/'call_attempts.jsonl'))
            if not records or not disconnect.eligible(records[-1]):return None
            record=records[-1];recovery.validate_record(run,record)
            plan=recovery.read(run/'request_plans'/(record['request_hash']+'.json'))
            recovery.check_action(run,record,plan['original_request'],plan['request'])
            batch.require_ready(cid,False,recovery.VERSION,name)
            cached=recovery.cached(run,record['request_hash'])
            recovery.archive_timeout(run,record,recovery.llm.recovery_settings(recovery.ROOT/'config.json'))
            pending=run/'inflight_request.json'
            if pending.exists():
                row=recovery.read(pending)
                if any(row.get(k)!=record.get(k) for k in ('request_hash','physical_request_hash','attempt')):
                    raise RuntimeError('different_request_inflight')
                pending.unlink()
            retry=recovery.read(run/'retry_state.json')
            if cached is None and time.time()<retry['next_attempt_at']:
                return {'case':cid,'run':name,'action':'waiting_600_seconds_and_backoff',
                    'request_hash':record['request_hash'],'not_before_epoch':retry['next_attempt_at'],'model_requests':0}
            archive=recovery.ROOT/'runtime_state/operator_recovery'/('early-disconnect-'+cid+'-'+name+'-'+str(time.time_ns()))
            archive.mkdir(parents=True)
            for source in (path,run/'progress.json',run/'summary.json',run/'retry_state.json'):
                if source.is_file():
                    target=archive/source.relative_to(recovery.ROOT);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
            review={'policy':disconnect.POLICY,'case':cid,'run':name,'epoch':time.time(),
                'request_hash':record['request_hash'],'physical_request_hash':record['physical_request_hash'],
                'prior_attempt':record['attempt'],'prior_record':record,'retry':retry,
                'complete_cached_response_reused':cached is not None,'prior_worker_archive':str(archive),
                'action':'native_manager_requeued','model_requests':0,'worker_launches':0}
            recovery.immutable(archive/'review.json',review)
            batch.atomic(path,{'case_id':cid,'run_name':name,'mock':False,'freeze_version':recovery.VERSION,
                'status':'blocked_dependency','reason':'authorized_early_disconnect_recovery','phase':'recovery_authorized',
                'disconnect_recovery_policy':disconnect.POLICY,'prior_worker_archive':str(archive),
                'authorized_epoch':review['epoch']})
            recovery.llm.append(recovery.ROOT/'runtime_state/early_disconnect_resumptions.jsonl',review)
            return {k:v for k,v in review.items() if k not in ('prior_record','retry')}


def main():
    os.umask(0o077);root=Path(sys.argv[1]).resolve();os.chdir(root)
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import entry
    batch,_=entry.install(root)
    import transport_recovery as recovery
    import disconnect_recovery as disconnect
    folder=root/'runtime_state/early_disconnect_recovery';folder.mkdir(exist_ok=True)
    with (folder/'resume.lock').open('a+') as singleton:
        fcntl.flock(singleton,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cycle=0
        while True:
            cycle+=1;results=[]
            for cid in recovery.CASES:
                for name in batch.RUNS:
                    try:result=requeue(batch,recovery,disconnect,cid,name)
                    except Exception as error:result={'case':cid,'run':name,'action':'will_recheck','error_type':type(error).__name__}
                    if result:results.append(result)
            resumed=any(x.get('action')=='native_manager_requeued' for x in results)
            if resumed and not batch.lock_held(batch.LOCK):
                state=batch.read_state()
                batch.background(False,tuple(state['selected_cases']),state['max_parallel'],True,tuple(state['selected_runs']))
            heartbeat={'policy':disconnect.POLICY,'experiment_id':recovery.EXPERIMENT,'freeze_version':recovery.VERSION,
                'pid':os.getpid(),'cycle':cycle,'epoch':time.time(),'results':results,'model_requests':0}
            batch.atomic(folder/'heartbeat.json',heartbeat)
            if results:print(json.dumps(heartbeat,ensure_ascii=False),flush=True)
            time.sleep(10)


if __name__=='__main__':main()
