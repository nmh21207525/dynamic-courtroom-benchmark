"""One isolated post-freeze transport fixture. Never a live model request."""
import contextlib,http.client,json,os,socket,sys,tempfile
from pathlib import Path
BASE=Path(__file__).resolve().parent;RUNTIME=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else BASE/'CourtFresh12';B=RUNTIME/'benchmark';sys.path.insert(0,str(B))
from freeze import verify
from engine import llm
from engine.ledger import Ledger
def main():
    version=verify()['version'];delays=[];physical=[];network=[]
    def deny(*a,**k):network.append(True);raise AssertionError('Offline network forbidden')
    socket.socket=deny
    os.environ['PACKY_API_KEY']='OFFLINE-TRANSPORT-FIXTURE-NOT-A-KEY'
    llm.assert_dispatch_allowed=lambda **k:None;llm.assert_runtime_allowed=lambda *a:None;llm.register_provider_failure=lambda *a:None
    @contextlib.contextmanager
    def capacity(*a):
        class Capacity:
            def success(self):pass
            def throttle(self,*a):pass
        yield Capacity()
    llm.provider_slot=capacity
    with tempfile.TemporaryDirectory(prefix='041-offline-recovery-') as d:
        run=Path(d);llm.atomic(run/'run_config.json',{'content_fingerprint':version})
        ledger=Ledger(run/'usage_ledger.jsonl',run_dir=run);ledger.set_context('offline-step-0')
        backend=llm.ResponsesBackend('packy','gpt-5.6-sol','high',ledger)
        def request(body):
            physical.append({'body':body,'key':backend._idempotency_key})
            attempt=len(physical)
            if attempt==3:raise TimeoutError('EXPLICIT OFFLINE simulated total timeout')
            if attempt==4:raise http.client.IncompleteRead(b'OFFLINE',5)
            text='{"value":' if attempt<=2 else '{"value":1}'
            return {'id':'OFFLINE-FIXTURE-'+str(attempt),'model':backend.model,'status':'completed','output_text':text,'usage':{'input_tokens':1,'output_tokens':1,'total_tokens':2}}
        backend._request=request;backend._wait=lambda delay:delays.append(delay)
        schema={'type':'object','properties':{'value':{'type':'integer'}},'required':['value'],'additionalProperties':False}
        assert backend.json_call('Offline technical fixture.','{"visible":["D00"]}',schema,role='R_DEFENSE')=={'value':1}
        records=[json.loads(l) for l in (run/'call_attempts.jsonl').read_text().splitlines()]
        assert len(records)==5 and sum(r['ok'] for r in records)==1 and len({r['request_hash'] for r in records})==1 and len({r['idempotency_key'] for r in records})==1
        assert all(p['body']==physical[0]['body'] and p['key']==physical[0]['key'] for p in physical)
        assert [r['retry_kind'] for r in records[:-1]]==['invalid_response','invalid_response','read_timeout','transport_disconnected']
        assert len(delays)==4 and all(delays[i]<delays[i+1] for i in range(3))
        assert not (run/'unknown_dispatch.json').exists() and not (run/'inflight_request.json').exists()
        assert not network and verify()['version']==version
        report={'artifact_kind':'post_freeze_offline_transport_fixture_not_formal_results','freeze_version':version,'all_passed':True,
            'model_api_calls':0,'network_attempts':0,'simulated_failures':['identical JSON truncation twice','timeout','disconnected partial response'],
            'attempts':5,'accepted_responses':1,'same_body_hash_slot_and_idempotency_key':True,'backoff_seconds':delays,
            'real_workers_events_scores_and_code_unchanged':True}
        path=B.parent/'acceptance-reports/transport-recovery-postfreeze.json';path.parent.mkdir(exist_ok=True);path.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print(json.dumps(report))
if __name__=='__main__':main()
