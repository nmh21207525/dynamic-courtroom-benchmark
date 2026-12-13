"""Only the one expressly authorized replacement hearing may be dispatched."""
import fcntl,json,os,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def execute(version):
    from launch_gate import require_case_ready
    from engine.run import run_one
    from engine.llm import atomic,redact
    from scoring.formal import grade_formal
    from replacement_policy import terminal,register_terminal,read
    scope=read(ROOT/'replacement_scope.json');cid=scope['case_id'];name=scope['run_name']
    assert (cid,name) in [('041','gpt_replacement_01'),('042','seed_replacement_01')]
    case=ROOT/'cases'/cid;run=case/'runs'/name;state=ROOT/'runtime_state';state.mkdir(parents=True,exist_ok=True)
    os.environ['COURT_CASE_ID']=cid
    with (state/'replacement.lock').open('a+') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:print('Existing replacement worker retained.');return 0
        require_case_ready(cid,version)
        status={'case_id':cid,'run_name':name,'experiment_id':scope['experiment_id'],'freeze_version':version,
            'pid':os.getpid(),'status':'running','phase':'court','replacement_trial':True,'started_epoch':time.time()}
        atomic(state/'replacement.json',status)
        try:
            prior=read(run/'summary.json') if (run/'summary.json').is_file() else {}
            if prior.get('status') in ('completed','agent_failure'):
                summary=prior
            else:
                profile=read(ROOT/'config.json')['lawyer_profiles'][name.split('_')[0]]
                summary=run_one(case,run,candidate=profile['provider'],mock=False,seed=8,
                    fingerprint=version,effort=profile['effort'])
            if summary['status']=='agent_failure':
                p=ROOT/'runtime_state/replacement_failure_registry.json'
                if not p.exists():register_terminal(case,run,version)
            else:assert summary['status']=='completed' and summary['procedure_completion']['complete']
            status.update(phase='grading',court_termination=summary['status']);atomic(state/'replacement.json',status)
            result=grade_formal(case,run)
            assert result['status']=='completed' and result['dual_scoring_completed']
            status.update(status='completed',phase='finished',dual_scoring_completed=True,
                actual_termination_round=summary['round'],scores={g:{k:v[k] for k in ('points','possible')} for g,v in result['graders'].items()},ended_epoch=time.time())
            atomic(state/'replacement.json',status);print(json.dumps(status,ensure_ascii=False));return 0
        except Exception as error:
            status.update(status='grading_failure' if status['phase']=='grading' else 'environment_failure',
                error_type=type(error).__name__,error=redact(error),lawyer_score_penalty=False,ended_epoch=time.time())
            atomic(state/'replacement.json',status);raise
