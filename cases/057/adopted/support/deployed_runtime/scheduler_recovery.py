"""Case coverage and cooperative release of a saved transport backoff."""
import inspect
import time

POLICY = 'fresh8-four-distinct-cases-v2-20261210'
MIN_BACKOFF_SECONDS = 1


def order_jobs(jobs, active, state):
    """Cover unrepresented cases first; oldest native dispatch wins ties."""
    def age(job):
        task=state['cases'][job[0]]['tasks'][job[1]]
        return (task.get('submitted_epoch', 0), job[0], job[1])
    remaining=sorted(jobs,key=age)
    represented={cid for cid,name in active}
    first=[];later=[]
    for job in remaining:
        if job[0] not in represented:
            first.append(job);represented.add(job[0])
        else:later.append(job)
    return first+later


def future_waits(batch,state):
    now=time.time()
    return any(task.get('next_retry_epoch',0)>now and
        task.get('status') not in batch.TERMINAL-batch.PREREQUISITES
        for row in state['cases'].values() for task in row.get('tasks',{}).values())


def maybe_yield(run,delay):
    import transport_recovery as recovery
    from risk_gate import DispatchBlocked
    if not recovery.scoped(run) or delay < MIN_BACKOFF_SECONDS:return
    policy=recovery.read(recovery.ROOT/'runtime_state/scheduling_policy.json')
    if (policy.get('policy')!=POLICY or policy.get('experiment_id')!=recovery.EXPERIMENT
            or policy.get('freeze_version')!=recovery.VERSION or policy.get('max_parallel')!=4):return
    retry=recovery.read(run/'retry_state.json')
    if (retry.get('next_attempt_at',0)<=time.time() or
            any((run/name).exists() for name in ('inflight_request.json','unknown_dispatch.json'))):return
    recovery.validate_record(run,retry)
    if recovery.cached(run,retry['request_hash']) is not None:return
    proof={'policy':POLICY,'request_hash':retry['request_hash'],'attempt':retry['attempt'],
        'not_before_epoch':retry['next_attempt_at'],'epoch':time.time(),
        'reason':'saved_transport_backoff_releases_worker_slot','state_advanced':False}
    recovery.immutable(run/'scheduler_yields'/(retry['request_hash']+'-'+str(retry['attempt'])+'.json'),proof)
    raise DispatchBlocked('blocked_dependency','authorized_transport_backoff')


def install(batch):
    import transport_recovery as recovery
    original=batch.schedule_task

    def schedule(cid,name,mock,version,row,child):
        result=original(cid,name,mock,version,row,child)
        if result!='queued' or mock or cid not in recovery.CASES or version!=recovery.VERSION:return result
        run=batch.run_path(cid,name,mock);retry=recovery.read(run/'retry_state.json')
        deadline=retry.get('next_attempt_at',0)
        if deadline>time.time() and not (run/'call_cache'/(str(retry.get('request_hash'))+'.json')).exists():
            row['tasks'][name].update(status='retry_wait',reason='authorized_transport_backoff',next_retry_epoch=deadline)
            return None
        return result

    batch.schedule_task=schedule
    # Use the frozen native manager loop, modifying only job ordering and the
    # idle condition. Keep worker ownership, locks, finalization and gates intact.
    source=inspect.getsource(batch.run_foreground)
    edits=[('            active = 0\n','            active = 0\n            active_jobs = []\n'),
        ('                    if action == "active":\n                        active += 1',
         '                    if action == "active":\n                        active_jobs.append((case_id, run_name))\n                        active += 1'),
        ('            jobs = [job for wave in rounds for job in wave]',
         '            jobs = _fresh8_order_jobs([job for wave in rounds for job in wave], active_jobs, state)'),
        ('            if not active and not jobs:\n',
         '            if not active and not jobs and not _fresh8_future_waits(state):\n')]
    for old,new in edits:
        if source.count(old)!=1:raise RuntimeError('frozen_scheduler_source_mismatch')
        source=source.replace(old,new)
    batch.__dict__['_fresh8_order_jobs']=order_jobs
    batch.__dict__['_fresh8_future_waits']=lambda state:future_waits(batch,state)
    namespace={}
    exec(compile(source,'<verified-fresh8-four-case-scheduler>','exec'),batch.__dict__,namespace)
    batch.run_foreground=namespace['run_foreground']
