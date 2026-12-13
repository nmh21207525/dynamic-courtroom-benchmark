"""Run only in a disposable native sandbox; transport can't leave this process."""
import json,os,shutil,sys,tempfile,hashlib
from pathlib import Path
def verify(rt,oldcase):
    sys.path.insert(0,str(rt));os.environ.pop('LEGAL_REFERENCE_RUNTIME',None)
    os.environ.update(PACKY_API_KEY='unused-offline-027-replay-key',ARK_API_KEY='unused-offline-027-ark-key')
    from engine import llm
    from engine.run import run_one
    case=rt/'027_Chiu'; run='calibration_reference'; old=oldcase/'runs'/run
    fail=lambda s: (_ for _ in ()).throw(ValueError('027 offline replay: '+s))
    record={}
    class Boundary(BaseException):pass
    def verify_boundary(self,body):
        slot=f'{self.ledger.context}/{self.ledger.ordinal}'
        request=json.loads(body['input'])
        if not(slot=='step-2/2' and request.get('action')=='rule_motion' and request.get('actual_motion',{}).get('target')=='preclusion'
               and self.model=='gpt-6.1-sol' and set(body['text']['format']['schema']['properties'])=={'decision','reason'}):
            record.update(unexpected_slot=slot);raise Boundary
        record.update(slot=slot,request_hash=hashlib.sha256(llm.canonical(dict(transport=self.transport,endpoint=self.base,slot=slot,body=body)).encode()).hexdigest())
        raise Boundary
    llm.ResponsesBackend._request=verify_boundary
    with tempfile.TemporaryDirectory() as td:
        clone=Path(td)/case.name;shutil.copytree(case,clone)
        r=clone/'runs'/run; conf=json.loads((r/'run_config.json').read_bytes())
        try:run_one(clone,r,profile='reference',mock=False,transport='codex_cli',fingerprint=conf['content_fingerprint'])
        except Boundary:pass
        if not record or record.get('unexpected_slot'):
            fail('unexpected first uncached request: '+str(record.get('unexpected_slot')))
        def normalized(p):
            return llm.canonical(json.loads(p.read_bytes()))
        if normalized(r/'state.json')!=normalized(old/'state.json'):fail('state differs after replay')
        if (r/'author_events.jsonl').read_bytes()!=(old/'author_events.jsonl').read_bytes():fail('event journal differs after replay')
        print('PROOF '+json.dumps(dict(**record,state_comparison='canonical JSON; list order preserved',event_journal='byte-identical',provider_calls=0)))
if __name__=='__main__':verify(*(Path(p) for p in sys.argv[1:]))
