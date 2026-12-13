"""Native requeue for verified export defects and authorized transport recovery."""
import fcntl
import json
import os
from pathlib import Path
import shutil
import sys
import time


def postamble_requeue(batch,recovery,postamble,cid,name):
    path,lock_path,_=batch.worker_paths(cid,name,False);worker=recovery.read(path)
    if (worker.get('status')!='environment_failure' or worker.get('reason')!='ModuleNotFoundError'
            or worker.get('mock') is not False or worker.get('freeze_version')!=recovery.VERSION
            or batch.owned_process(worker)):return None
    run=batch.run_path(cid,name,False)
    with lock_path.open('a+') as hold:
        try:fcntl.flock(hold,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return None
        if recovery.read(path)!=worker or batch.owned_process(worker):return None
        if any((run/name).exists() for name in ('inflight_request.json','unknown_dispatch.json')):return None
        from engine.world import World
        from engine.output_exports import configured_jurors
        state=recovery.read(run/'state.json')
        if state.get('stage')!='done' or recovery.read(run/'summary.json').get('status')!='completed':return None
        postamble.checked_inputs(run,state,configured_jurors(World(run.parents[1]/'world')))
        batch.require_ready(cid,False,recovery.VERSION,name)
        archive=recovery.ROOT/'runtime_state/operator_recovery'/('postamble-'+cid+'-'+name+'-'+str(time.time_ns()))
        archive.mkdir(parents=True)
        for source in (path,run/'progress.json',run/'summary.json',run/'jury_record.json'):
            if source.is_file():
                target=archive/source.relative_to(recovery.ROOT);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source,target)
        proof={'policy':postamble.POLICY,'case':cid,'run':name,'epoch':time.time(),'native_hearing_complete':True,
            'prior_worker_archive':str(archive),'court_model_calls_to_repeat':0,'action':'native_manager_requeued'}
        recovery.immutable(archive/'review.json',proof)
        batch.atomic(path,{'case_id':cid,'run_name':name,'mock':False,'freeze_version':recovery.VERSION,
            'status':'blocked_dependency','reason':'verified_postamble_recovery','phase':'recovery_authorized',
            'postamble_policy':postamble.POLICY,'prior_worker_archive':str(archive),'authorized_epoch':proof['epoch']})
        recovery.llm.append(recovery.ROOT/'runtime_state/postamble_resumptions.jsonl',proof)
        return proof


def main():
    os.umask(0o077);root=Path(sys.argv[1]).resolve();os.chdir(root)
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    import entry
    batch,_=entry.install(root)
    import transport_recovery as recovery
    import disconnect_recovery as disconnect
    import postamble_recovery as postamble
    import resume_disconnects,resume_judges,resume_identity
    folder=root/'runtime_state/recovery_extensions';folder.mkdir(exist_ok=True)
    with (folder/'resume.lock').open('a+') as singleton:
        fcntl.flock(singleton,fcntl.LOCK_EX|fcntl.LOCK_NB)
        cycle=0
        while True:
            cycle+=1;results=[]
            for cid in recovery.CASES:
                for name in batch.RUNS:
                    for kind,fn in [('disconnect',lambda:resume_disconnects.requeue(batch,recovery,disconnect,cid,name)),
                            ('truncation',lambda:resume_judges.requeue(batch,cid,name)),
                            ('model_receipt',lambda:resume_identity.requeue(batch,cid,name)),
                            ('postamble',lambda:postamble_requeue(batch,recovery,postamble,cid,name))]:
                        try:result=fn()
                        except FileNotFoundError:continue
                        except Exception as error:result={'case':cid,'run':name,'handler':kind,'action':'will_recheck','error_type':type(error).__name__}
                        if result and result.get('action')!='active_worker_unchanged':results.append(result)
            if any(x.get('action')=='native_manager_requeued' for x in results) and not batch.lock_held(batch.LOCK):
                state=batch.read_state();batch.background(False,tuple(state['selected_cases']),state['max_parallel'],True,tuple(state['selected_runs']))
            record={'epoch':time.time(),'pid':os.getpid(),'cycle':cycle,'experiment_id':recovery.EXPERIMENT,
                'freeze_version':recovery.VERSION,'results':results,'model_requests':0}
            batch.atomic(folder/'heartbeat.json',record)
            if results:print(json.dumps(record,ensure_ascii=False),flush=True)
            time.sleep(10)


if __name__=='__main__':main()
