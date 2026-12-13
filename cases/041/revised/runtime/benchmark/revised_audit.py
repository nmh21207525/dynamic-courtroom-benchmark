"""Recompute one completed hearing's two totals and verify each real receipt."""
import collections,datetime,hashlib,json,os,sys
from pathlib import Path
def read(p):return json.loads(p.read_bytes())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main(rt,cid,name,out):
    b=rt/'benchmark';sys.path[:0]=[str(b),str(rt)]
    from freeze import verify
    from engine.journal import Journal
    from scoring import formal
    frozen=verify();case=b/'cases'/cid;run=case/'runs'/name
    snapshot=formal._snapshot(case,run);summary=read(run/'formal_scores/summary.json');court=read(run/'summary.json')
    assert not snapshot['mock'] and court['mock'] is False and court['status'] in ('completed','agent_failure')
    assert snapshot.get('failure') or snapshot['completion']['complete']
    assert Journal(run/'author_events.jsonl').verify() and read(run/'formal_scores/binding.json')==snapshot['binding']
    assert summary['status']=='completed' and summary['dual_scoring_completed'] is True
    assert summary['summary_sha256']==formal.digest({k:v for k,v in summary.items() if k!='summary_sha256'})
    scores={};proof_index=[]
    for grader in formal.GRADERS:
        accepted,severe,history,proofs,issues,pending=formal._accepted(run/'formal_scores',snapshot['binding_sha256'],grader,snapshot)
        assert not pending and not issues and proofs and set(accepted)=={i['id'] for i in snapshot['subjective']}
        total=formal._total(snapshot,{'items':[accepted[i['id']] for i in snapshot['subjective']],'severe_errors':list(severe.values())},'combined_rubric')
        assert total==summary['graders'][grader] and total['possible']==64 and total['status']=='completed'
        for proof in proofs:
            formal._verify_proof(run,proof);cache=read(run/'call_cache'/(proof['request_hash']+'.json'));receipt=cache['response']['raw_id']
            assert receipt and not any(s in receipt.lower() for s in ('offline','synthetic'))
            proof_index.append({'grader':grader,**proof,'provider_receipt_id':receipt,'model_identity':cache['response']['model_identity']})
        scores[grader]={**total,'verified_real_grader_receipts':len(proofs)}
    slots=collections.defaultdict(set);counts=collections.Counter();keys=collections.defaultdict(set);court_receipts=0;unknown_usage=0
    for row in formal.rows(run/'call_attempts.jsonl'):
        if row.get('request_hash') and row.get('idempotency_key'):keys[row['request_hash']].add(row['idempotency_key'])
        if row.get('ok'):
            slots[(row['slot'],row['provider'],row['role'])].add(row['request_hash']);counts[row['request_hash']]+=1
            cache=read(run/'call_cache'/(row['request_hash']+'.json'))
            assert cache['record']['ok'] is True and cache['request_hash']==row['request_hash']
            assert cache['response']['raw_id'] and not any(s in cache['response']['raw_id'].lower() for s in ('offline','synthetic'))
            assert cache['response']['model_identity']['match'] in ('exact','known_provider_alias')
            court_receipts+=row['role']!='SCORER'
        elif row.get('usage_unknown'):unknown_usage+=1
    assert all(len(v)==1 for v in slots.values()) and all(v==1 for v in counts.values())
    assert all(len(v)==1 for v in keys.values())
    for marker in ('inflight_request.json','unknown_dispatch.json','OPERATOR_PROTOCOL_HOLD.json'):assert not (run/marker).exists()
    scope=read(b/'replacement_scope.json') if (b/'replacement_scope.json').exists() else None
    if scope:assert name in scope['run_names']
    terminal_feedback=[]
    if snapshot.get('failure'):
        events=Journal(run/'author_events.jsonl').entries[-4:]
        responses=[r for r in formal.rows(run/'model_io.jsonl') if r.get('role')=='R_DEFENSE' and r.get('response',{}).get('raw_id') and not r.get('error')]
        for rejected,following in zip(events[:-1],responses[-3:]):
            wire=following['request']['input'];wire=wire[0]['content'][0]['text'] if isinstance(wire,list) else wire
            payload=json.loads(wire)
            assert any(t.get('action')=='rejected' and t.get('message')==rejected['text'] for t in payload['recent_tool_results'])
            terminal_feedback.append({'rejected_event':rejected['event_id'],'reason':rejected['text'],'next_request_slot':following['slot'],'next_request_hash':following['request_hash'],'procedural_feedback_in_actual_request':True})
    result={'case_id':cid,'run':name,'lawyer':name.split('_')[0],'freeze_version':frozen['version'],'run_config_fingerprint':read(run/'run_config.json')['content_fingerprint'],
        'binding_sha256':snapshot['binding_sha256'],'original_design_rounds':13 if cid=='041' else 31,'original_rubric_sha256':sha(case/'rubric/rubric.json'),
        'court_termination':court['status'],'court_procedure_completed':bool(snapshot['completion']['complete']),'actual_termination_round':court['round'],'actual_termination_stage':court['stage'],
        'actual_events':len(Journal(run/'author_events.jsonl').entries),'dual_scoring_completed':True,'original_possible':64,'scores':scores,'proofs':proof_index,
        'accepted_court_receipts':court_receipts,'accepted_grader_receipts':len(counts)-court_receipts,'duplicate_accepted_slots':0,'retry_idempotency_keys_stable':True,'unknown_usage_failure_records_preserved':unknown_usage,
        'replacement_trial':False,'interface_revised_experiment':True,'replacement_scope':scope,'terminal_invalid_action_feedback':terminal_feedback,'host':os.uname().nodename,'at':datetime.datetime.now().astimezone().isoformat()}
    out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'case_id':cid,'run':name,'court_termination':court['status'],'round':court['round'],'scores':{g:total['points'] for g,total in scores.items()},'report':str(out)}))
if __name__=='__main__':main(Path(sys.argv[1]).resolve(),sys.argv[2],sys.argv[3],Path(sys.argv[4]).resolve())
