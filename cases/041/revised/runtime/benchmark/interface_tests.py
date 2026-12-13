"""Three composite offline acceptance scenarios, never a formal model call."""
import collections,copy,hashlib,json,os,socket,sys,tempfile,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
def run_tests(output):
    from engine.case041.case041_service import Court,Rejected
    from engine.case041.case041 import Engine
    from engine.engine import RunState
    from engine.world import World
    from engine.journal import Journal
    from engine.ledger import Ledger
    from engine import llm
    from engine.total_deadline import deadline
    from engine.run import start_checkpoint,recover_checkpoint
    case=ROOT/'cases/041';results={};blocked=[]
    def network_denied(*a,**k):blocked.append('network');raise AssertionError('Offline network forbidden')
    original_socket=socket.socket;socket.socket=network_denied
    def action(name,target=None,query=None,text=''):
        return dict(action=name,target=target,text=text,references=[],purpose=None,query=query,objection_id=None,detail_keys=[],detail_values=[])
    try:
        # 1: public tool contract, visibility, late disclosure, all original gates.
        authority=object();court=Court(case,authority);session=court.issue('R_DEFENSE',authority)
        v=court.view(session);assert not v['requestable_documents'] and 'request_discovery' not in v['allowed_actions']
        hidden=[did for did in court.docs if not court.visible('R_DEFENSE',did)]
        a=court.act(session,dict(action='search_record',target=None,reason='borden'))
        b=court.act(session,dict(action='search_record',target='D_INDICTMENT',reason='borden'))
        assert a['matches'] and b['matches'] and all(r['doc_id']=='D_INDICTMENT' for r in b['matches'])
        messages=[]
        for name,target in [('search_record','invented_record'),('request_discovery',None)]:
            try:court.act(session,dict(action=name,target=target,reason='Search or request current sources.'))
            except Rejected as e:messages.append(str(e))
            else:raise AssertionError('Invalid request accepted')
        assert all(did not in ' '.join(messages) for did in hidden)
        assert 'JSON null' in messages[0] and 'D_INDICTMENT' in messages[0] and 'no requestable materials' in messages[1]
        court.s['stage_index']=next(i for i,s in enumerate(court.stages) if s['round']==6)
        v=court.view(session);assert 'request_discovery' in v['allowed_actions'] and v['requestable_documents']
        did=v['requestable_documents'][0]['doc_id'];result=court.act(session,dict(action='request_discovery',target=did,reason='Request the currently listed source.'))
        assert court.visible('R_DEFENSE',did) and did in result['disclosed']
        assert 'request_discovery' not in court.view(session)['allowed_actions']
        results['public_contract']={'passed':True,'null_search_hits':len(a['matches']),'visible_doc_hits':len(b['matches']),
            'invalid_target_feedback':messages,'no_hidden_ids_in_feedback':True,'empty_discovery_action_removed':True,
            'later_gate_legal_request':did,'gate_open_round':6,'requested_material_not_auto_admitted':True}
        # 2: exact next model input receives rejection, search, successful artifact, pass.
        class Fixed:
            def __init__(self,choices):self.choices=choices;self.inputs=[]
            def json_call(self,i,p,*a,**k):self.inputs.append(json.loads(p));return self.choices.pop(0)
        class NoService:
            def json_call(self,*a,**k):raise AssertionError('Unexpected model service in offline test')
        (case/'offline_tests').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='041-feedback-',dir=str(case/'offline_tests')) as d:
            run=Path(d);backend=Fixed([action('search_record','invalid_catalog','borden'),action('search_record',None,'borden'),
                action('write_artifact','examination_outline.md',text='Offline fixture: private sourced preparation note.'),action('pass')])
            eng=Engine(World(case/'world'),RunState(run/'state.json'),Journal(run/'author_events.jsonl'),defense_backend=backend,env_backend=NoService(),judge_backend=NoService(),mock=False)
            eng.step();eng.state.save()
            assert backend.inputs[1]['recent_tool_results'][0]['action']=='rejected'
            assert backend.inputs[2]['recent_tool_results'][0]['action']=='search_record'
            latest=backend.inputs[3]['recent_tool_results'];assert latest[0]['action']=='write_artifact' and latest[0]['result']['saved']=='examination_outline.md'
            assert eng.court.stage['stage_id']=='r1_jury_selection' and eng.court.stage['round']==1
            restored=Engine(World(case/'world'),RunState(run/'state.json'),Journal(run/'author_events.jsonl'),defense_backend=backend,env_backend=NoService(),mock=False)
            assert restored.controller.last_tools==eng.controller.last_tools
            assert 'request_discovery' not in backend.inputs[0]['tool_help']['executable_actions'] and 'JSON null' in backend.inputs[0]['tool_help']['search_record']
            results['latest_result_and_phase']={'passed':True,'next_inputs':['rejection','search_result','artifact_success'],
                'artifact_feedback':latest,'pass_ending_stage':eng.court.stage['stage_id'],'round':1,'context_roundtrip_exact':True}
        # 3: real cache, ledger and whole-step restoration; simulated transport only.
        gate=llm.assert_dispatch_allowed;runtime=llm.assert_runtime_allowed;capacity=llm.provider_slot
        from contextlib import contextmanager
        @contextmanager
        def slot(*a,**k):
            class Capacity:
                def success(self):pass
                def throttle(self,*a):pass
            yield Capacity()
        llm.assert_dispatch_allowed=lambda **k:None;llm.assert_runtime_allowed=lambda *a:None;llm.provider_slot=slot
        prior=os.environ.get('PACKY_API_KEY');os.environ['PACKY_API_KEY']='offline-fixture-only-never-a-credential'
        physical=[]
        try:
            with tempfile.TemporaryDirectory(prefix='041-resume-') as d:
                run=Path(d);llm.atomic(run/'run_config.json',{'content_fingerprint':'offline-fixture'})
                llm.atomic(run/'state.json',{'latest':'before-step'})
                start_checkpoint(run,0)
                def backend():
                    ledger=Ledger(run/'usage_ledger.jsonl',run_dir=run);ledger.set_context('step-0')
                    obj=llm.ResponsesBackend('packy','gpt-5.6-sol','high',ledger)
                    def fake(body):
                        physical.append(copy.deepcopy(body))
                        return {'id':'offline-fixture-receipt','model':'gpt-5.6-sol','status':'completed','usage':{'input_tokens':3,'output_tokens':2,'total_tokens':5},'output':[{'type':'message','content':[{'type':'output_text','text':'{"value":1}'}]}]}
                    obj._request=fake;return obj
                contract={'type':'object','properties':{'value':{'type':'integer'}},'required':['value'],'additionalProperties':False}
                first=backend().json_call('Offline fixture.',json.dumps({'visible':['D00']}),contract,role='R_DEFENSE')
                llm.atomic(run/'state.json',{'latest':'interrupted-step'})
                recover_checkpoint(run);assert json.loads((run/'state.json').read_text())=={'latest':'before-step'}
                second=backend().json_call('Offline fixture.',json.dumps({'visible':['D00']}),contract,role='R_DEFENSE')
                assert first==second and len(physical)==1
                try:backend().json_call('Offline fixture.',json.dumps({'visible':['different']}),contract,role='R_DEFENSE')
                except llm.BackendError as e:assert 'logical_request_changed_after_checkpoint' in str(e)
                else:raise AssertionError('Changed accepted action resubmitted')
                attempts=[json.loads(l) for l in (run/'call_attempts.jsonl').read_text().splitlines()]
                assert len([r for r in attempts if r.get('ok')])==1
                probe=backend();assert probe._retry_kind(TimeoutError(),'')=='read_timeout'
                import http.client
                assert probe._retry_kind(http.client.IncompleteRead(b'',1),'')=='transport_disconnected'
                assert probe._retry_kind(llm.BackendError('invalid_json'),'')=='invalid_response'
                started=time.monotonic()
                try:
                    with deadline(0.05):time.sleep(0.4)
                except TimeoutError:pass
                else:raise AssertionError('Total deadline not enforced')
                assert time.monotonic()-started<0.3
                results['resume_and_recovery']={'passed':True,'physical_fixture_calls':len(physical),'accepted_logical_responses':1,
                    'changed_request_blocked':True,'checkpoint_restored':True,'cached_success_reused':True,
                    'timeout_disconnect_truncation_classified_as_technical':True,'total_deadline_enforced':True}
        finally:
            llm.assert_dispatch_allowed=gate;llm.assert_runtime_allowed=runtime;llm.provider_slot=capacity
            if prior is None:os.environ.pop('PACKY_API_KEY',None)
            else:os.environ['PACKY_API_KEY']=prior
        assert not blocked
        result={'artifact_kind':'offline_targeted_acceptance_not_formal_scores','all_passed':True,'model_api_calls':0,
            'cases':results,'network_attempts':0,'tested_code_hashes':{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in (
                'engine/case041/case041_service.py','engine/case041/case041_controller.py','engine/llm.py','engine/total_deadline.py','replacement_entry.py','replacement_policy.py','scoring/formal.py')}}
        Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n');print(json.dumps(result,ensure_ascii=False))
        return result
    finally:socket.socket=original_socket
if __name__=='__main__':run_tests(sys.argv[1])
