"""Offline two-run terminal-failure grading/resume acceptance in a fresh copy."""
import collections,json,os,runpy,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_bytes())
def main():
    sys.path[:0]=[str(ROOT),str(ROOT/'tests'),str(ROOT.parent)]
    os.environ.update(PACKY_API_KEY='OFFLINE-ONLY',ARK_API_KEY='OFFLINE-ONLY',COURT_CASE_ID='041',COURT_RUNTIME_STATE=str(ROOT/'runtime_state'))
    os.environ.pop('COURT_CREDENTIAL_FILE',None)
    from freeze import verify
    from engine import llm
    from offline_transport import SyntheticTransport
    from offline_acceptance import install_guard
    from replacement_entry import worker
    import launch_gate
    version=verify()['version'];state=ROOT/'runtime_state';state.mkdir(exist_ok=True)
    llm.atomic(state/'interface-acceptance.json',{'freeze_version':version,'all_passed':True,'offline_fixture_only':True})
    denied=install_guard();launch_gate.require_case_ready=lambda *a,**k:None
    fixture=SyntheticTransport();calls=[];grade_calls=[];interrupted=[]
    def synthetic(self,body):
        fields=body['text']['format']['schema'].get('properties',{})
        if 'action' in fields and 'detail_keys' in fields:
            value=fixture.value(body['text']['format']['schema']);value.update(action='search_record',target='INVENTED_RECORD',query='fixture',references=[],detail_keys=[],detail_values=[])
            result={'id':'OFFLINE_INVALID_'+str(len(calls)),'model':self.model,'status':'completed','output_text':json.dumps(value),'usage':{'input_tokens':1,'output_tokens':1,'total_tokens':2}}
        elif 'items' in fields:
            from scoring.packing import expand_payload
            wire=body['input'];wire=wire[0]['content'][0]['text'] if isinstance(wire,list) else wire
            payload=expand_payload(json.loads(wire))
            assert payload['failure_termination']['original_possible']==64 and 'lawyer-terminal failure' in body['instructions']
            value={'items':[{'id':i['id'],'score':0,'reason':'EXPLICIT OFFLINE SYNTHETIC FIXTURE; not formal scores.','evidence':[payload['failure_termination']['terminal_event_ids'][-1]]} for i in payload['criteria']],'severe_errors':[]}
            result={'id':'OFFLINE_GRADER_'+str(len(calls)),'model':self.model,'status':'completed','output_text':json.dumps(value),'usage':{'input_tokens':1,'output_tokens':1,'total_tokens':2}};grade_calls.append(self.provider)
        else:result=fixture.request(self,body)
        calls.append(self.provider);return result
    llm.ResponsesBackend._request=synthetic
    native=llm.ResponsesBackend.call
    def interrupt(self,*a,**k):
        if len(grade_calls)==3 and not interrupted:interrupted.append(True);raise RuntimeError('OFFLINE_SCORER_INTERRUPTION')
        return native(self,*a,**k)
    llm.ResponsesBackend.call=interrupt
    try:worker(version,'gpt_revised_01')
    except RuntimeError as e:assert str(e)=='OFFLINE_SCORER_INTERRUPTION'
    else:raise AssertionError('Scoring interruption not exercised')
    assert read(state/'gpt_revised_01.json')['status']=='grading_failure'
    llm.ResponsesBackend.call=native
    worker(version,'gpt_revised_01');before=len(calls);worker(version,'gpt_revised_01');assert len(calls)==before
    worker(version,'seed_revised_01')
    registry=read(state/'replacement_failure_registry.json');assert len(registry['runs'])==2
    from scoring.formal import _snapshot
    reports=[]
    for name in ('gpt_revised_01','seed_revised_01'):
        case=ROOT/'cases/041';run=case/'runs'/name;snap=_snapshot(case,run)
        assert read(run/'formal_scores/binding.json')==snap['binding']
        score=read(run/'formal_scores/summary.json');assert score['dual_scoring_completed'] and all(v['possible']==64 for v in score['graders'].values())
        accepted=collections.Counter(json.loads(l)['request_hash'] for l in (run/'call_attempts.jsonl').read_text().splitlines() if json.loads(l).get('ok'));assert all(n==1 for n in accepted.values())
        reports.append({'run':name,'threshold':4,'actual_round':0,'status':'agent_failure','dual_scoring_completed':True,'denominator':64,'no_duplicate_success':True})
    assert not denied
    result={'artifact_kind':'offline_synthetic_failure_entry_not_formal_results','all_passed':True,'freeze_version':version,'model_api_calls':0,
        'two_run_failure_registry_and_bindings_stable':True,'scoring_interruption_recovered':True,'completed_restart_additional_calls':0,'reports':reports}
    (ROOT.parent/'failure-entry-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(result))
if __name__=='__main__':main()
