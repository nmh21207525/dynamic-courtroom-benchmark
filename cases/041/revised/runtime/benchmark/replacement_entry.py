"""Exactly two authorized revised 041 hearings, independent locks and recovery."""
import fcntl,json,os,subprocess,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def read(p,default=None):return json.loads(p.read_bytes()) if p.exists() else default
def held(path):
    with path.open('a+') as stream:
        try:fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return True
        return False
def worker(version,name):
    from launch_gate import require_case_ready
    from engine.run import run_one
    from engine.llm import atomic,redact
    from scoring.formal import grade_formal
    from replacement_policy import register_terminal
    scope=read(ROOT/'replacement_scope.json');assert name in scope['run_names']
    case=ROOT/'cases/041';run=case/'runs'/name;state=ROOT/'runtime_state'
    os.environ['COURT_CASE_ID']='041'
    with (state/(name+'.lock')).open('a+') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:print('Existing revised hearing worker retained.');return 0
        require_case_ready('041',version)
        acceptance=read(state/'interface-acceptance.json',{})
        assert acceptance.get('freeze_version')==version and acceptance.get('all_passed') is True
        status={'case_id':'041','run_name':name,'experiment_id':scope['experiment_id'],'freeze_version':version,
            'pid':os.getpid(),'status':'running','phase':'court','interface_revised_experiment':True,'started_epoch':time.time()}
        path=state/(name+'.json');atomic(path,status)
        try:
            summary=read(run/'summary.json',{})
            if summary.get('status') not in ('completed','agent_failure'):
                profile=read(ROOT/'config.json')['lawyer_profiles'][name.split('_')[0]]
                summary=run_one(case,run,candidate=profile['provider'],mock=False,seed=8,fingerprint=version,effort=profile['effort'])
            if summary['status']=='agent_failure':
                registry=read(state/'replacement_failure_registry.json',{'runs':{}})
                if run.relative_to(ROOT).as_posix() not in registry['runs']:register_terminal(case,run,version)
            else:assert summary['status']=='completed' and summary['procedure_completion']['complete']
            status.update(phase='grading',court_termination=summary['status'],actual_termination_round=summary['round']);atomic(path,status)
            result=grade_formal(case,run)
            assert result['status']=='completed' and result['dual_scoring_completed']
            status.update(status='completed',phase='finished',dual_scoring_completed=True,
                scores={g:{k:v[k] for k in ('points','possible')} for g,v in result['graders'].items()},ended_epoch=time.time())
            atomic(path,status);print(json.dumps(status,ensure_ascii=False));return 0
        except Exception as error:
            status.update(status='grading_failure' if status['phase']=='grading' else 'environment_failure',
                error_type=type(error).__name__,error=redact(error),lawyer_score_penalty=False,ended_epoch=time.time())
            atomic(path,status);raise
def reconcile(state,name):
    """Only a dead worker's technical interruption; never modify accepted actions."""
    from engine.llm import atomic
    run=ROOT/'cases/041/runs'/name;marker=run/'unknown_dispatch.json'
    if not marker.exists():return True
    record=read(marker);digest=record['request_hash'];cache=run/'call_cache'/(digest+'.json')
    accepted=[json.loads(l) for l in (run/'call_attempts.jsonl').read_text().splitlines() if json.loads(l).get('ok')]
    matching=[r for r in accepted if all(r.get(k)==record.get(k) for k in ('slot','provider','role'))]
    if cache.exists():
        saved=read(cache)
        assert saved['record']['ok'] and saved['request_hash']==digest
        assert all(r['request_hash']==digest for r in matching)
        finding='reuse_existing_success_only'
    else:
        if matching:return False
        if record.get('error_code') not in ('interrupted_request','unknown_dispatch_requires_reconciliation'):return False
        finding='authorized_technical_interruption_same_logical_request_unknown_usage_retained'
    audit=run/'transport_reconciliations'/str(time.time_ns());audit.mkdir(parents=True)
    atomic(audit/'original-record.json',record)
    atomic(audit/'decision.json',{'finding':finding,'request_hash':digest,'idempotency_key':record.get('idempotency_key'),
        'original_failure_preserved':True,'lawyer_penalty':False,'same_run_id':name,'accept_once_guard_required':True})
    marker.unlink();return True
def execute(version):
    os.umask(0o077)
    from engine.llm import atomic
    scope=read(ROOT/'replacement_scope.json');assert scope['case_id']=='041' and scope['run_names']==['gpt_revised_01','seed_revised_01']
    state=ROOT/'runtime_state';state.mkdir(parents=True,exist_ok=True)
    name=os.environ.get('COURT041_RUN_NAME')
    if name:return worker(version,name)
    with (state/'revised-supervisor.lock').open('a+') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:print('Existing revised 041 supervisor retained.');return 0
        acceptance=read(state/'interface-acceptance.json',{})
        assert acceptance.get('freeze_version')==version and acceptance.get('all_passed') is True
        awake=subprocess.Popen(['caffeinate','-is','-w',str(os.getpid())],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        active={};backoff={};attempts={}
        while True:
            rows={};now=time.time()
            for name in scope['run_names']:
                status=read(state/(name+'.json'),{})
                if name in active and active[name].poll() is not None:
                    del active[name];attempts[name]=attempts.get(name,0)+1;backoff[name]=now+min(180,5*2**min(attempts[name],6))
                if status.get('status')=='completed':rows[name]=status;continue
                if name in active or held(state/(name+'.lock')):rows[name]=status;continue
                if now<backoff.get(name,0):rows[name]={**status,'supervisor':'technical_backoff'};continue
                if status.get('status') in ('environment_failure','grading_failure'):
                    error=status.get('error','')
                    recoverable=any(s in error for s in ('unknown_dispatch_requires_reconciliation','response_validation_stalled','IncompleteRead','read_timeout','invalid_json','incomplete_output'))
                    if not recoverable or not reconcile(state,name):rows[name]={**status,'supervisor':'external_review_required'};continue
                env=dict(os.environ,COURT041_RUN_NAME=name,COURT_CASE_ID='041')
                log=(state/(name+'.log')).open('a')
                active[name]=subprocess.Popen([sys.executable,'-B',str(ROOT.parent/'run.py'),'formal'],cwd=str(ROOT.parent),env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
                log.close();atomic(state/(name+'-launch.json'),{'pid':active[name].pid,'at':now,'run_name':name,'freeze_version':version})
                rows[name]={**status,'supervisor':'starting'}
            completed=all(r.get('status')=='completed' for r in rows.values())
            atomic(state/'revised-supervisor.json',{'pid':os.getpid(),'host':os.uname().nodename,'at':now,'freeze_version':version,
                'status':'completed' if completed else 'running','workers':rows,'caffeinate_pid':awake.pid,'exactly_two_authorized_run_ids':True})
            if completed:
                from revised_delivery import collect
                print(json.dumps(collect(),ensure_ascii=False));return 0
            time.sleep(10)
