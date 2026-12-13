"""End at the unchanged native four-rejection threshold, then bind that prefix."""
import collections, hashlib, json
from pathlib import Path
ROOT=Path(__file__).resolve().parent
MESSAGES={'041':'Repeated invalid candidate actions; preserved without invented completion.',
          '042':'Repeated invalid candidate actions; save the actual incomplete run without an invented completion.'}
def read(p):return json.loads(p.read_bytes())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def capture_terminal(engine,error):
    scope=read(ROOT/'replacement_scope.json');cid=scope['case_id']
    if str(error)!=MESSAGES[cid] or type(error) is not RuntimeError:return False
    engine.flush();engine.sync();events=engine.journal.entries
    assert len(events)>=4 and all(e['kind']=='action_rejected' and e['actor']=='SERVICE' for e in events[-4:])
    assert not engine.world.execution_completion(engine.state.d,events)['complete']
    engine.state.d.setdefault('flags',{})['agent_failure']={'status':'agent_failure',
        'reason':'four_consecutive_invalid_candidate_actions','threshold':4,'stage':engine.state.d['stage'],
        'round':engine.state.d['round'],'terminal_event_ids':[e['event_id'] for e in events[-4:]],
        'actual_event_count':len(events),'original_error':str(error)}
    return True
def terminal(state,events):
    flag=state.get('flags',{}).get('agent_failure')
    if not flag or flag.get('reason')!='four_consecutive_invalid_candidate_actions':return None
    assert flag['threshold']==4 and flag['actual_event_count']==len(events)
    assert flag['stage']==state['stage'] and flag['round']==state['round']
    assert [e['event_id'] for e in events[-4:]]==flag['terminal_event_ids']
    assert all(e['kind']=='action_rejected' and e['actor']=='SERVICE' for e in events[-4:])
    assert not state.get('flags',{}).get('verdict')
    return flag
def register_terminal(case,run,version):
    from engine.llm import atomic
    from engine.journal import Journal
    flag=terminal(read(run/'state.json'),Journal(run/'author_events.jsonl').entries)
    assert flag and Journal(run/'author_events.jsonl').verify()
    summary=read(run/'summary.json');config=read(run/'run_config.json')
    assert summary['status']=='agent_failure' and config['mock'] is False
    assert not summary['procedure_completion']['complete']
    accepted=collections.Counter();slots=collections.defaultdict(set);receipts={}
    for line in (run/'call_attempts.jsonl').read_text().splitlines():
        row=json.loads(line)
        if row.get('ok'):
            accepted[row['request_hash']]+=1
            slots[(row['slot'],row['provider'],row['role'])].add(row['request_hash'])
            receipts[row['request_hash']]=sha(run/'call_cache'/(row['request_hash']+'.json'))
    assert all(n==1 for n in accepted.values()) and all(len(s)==1 for s in slots.values())
    for marker in ('inflight_request.json','unknown_dispatch.json','OPERATOR_PROTOCOL_HOLD.json'):assert not (run/marker).exists()
    files={name:sha(run/name) for name in ['state.json','author_events.jsonl','run_config.json','summary.json']}
    files.update({p.relative_to(run).as_posix():sha(p) for p in (run/'artifacts').glob('*') if p.is_file()})
    entry={'case_id':case.name,'outcome':'agent_failure','attribution':'four_consecutive_invalid_candidate_actions',
        'terminal_stage':flag['stage'],'terminal_round':flag['round'],'terminal_event_ids':flag['terminal_event_ids'],
        'actual_event_count':flag['actual_event_count'],'original_possible':sum(i['max_points'] for i in read(case/'rubric/rubric.json')['criteria']),
        'original_rubric_sha256':sha(case/'rubric/rubric.json'),'files':files,'review_files':{},'original_receipts':receipts,
        'replacement_freeze_version':version,'new_trial_after_failure':False}
    from scoring.failure_support import POLICY_ID
    record={'policy_id':POLICY_ID,'runs':{run.relative_to(ROOT).as_posix():entry}}
    p=ROOT/'runtime_state/replacement_failure_registry.json'
    import fcntl
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.with_suffix('.lock').open('a+') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        prior=read(p) if p.exists() else {'policy_id':POLICY_ID,'runs':{}}
        assert prior['policy_id']==POLICY_ID
        key=run.relative_to(ROOT).as_posix()
        if key in prior['runs']:assert prior['runs'][key]==entry
        else:prior['runs'][key]=entry
        atomic(p,prior)
