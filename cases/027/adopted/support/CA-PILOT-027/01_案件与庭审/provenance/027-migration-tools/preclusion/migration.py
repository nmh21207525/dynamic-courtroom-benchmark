"""Verified call-cache import for a separate 027 runtime. Never transfer courtroom state."""
from pathlib import Path
import hashlib, json, os, re, subprocess, sys

REL = Path('native/027/027_Chiu')
TARGET = '9f6a3c8ceaa1'
RULE = 'A preclusion response supplies no unrelated source/route limit.'
RUN = 'calibration_reference'

def need(test, why):
    if not test: raise ValueError('027 replay: ' + why)

def safe(p):
    p=Path(p).absolute()
    need(p.resolve()==p,'refusing redirected path: '+str(p))
    return p

def raw(p):
    return safe(p).read_bytes()

def data(p):
    return json.loads(raw(p))

def canon(x):
    return json.dumps(x,ensure_ascii=False,separators=(',',':'),sort_keys=True,allow_nan=False).encode()

def sha(b): return hashlib.sha256(b).hexdigest()

def fp(case):
    code=("from pathlib import Path; import sys;sys.path.insert(0,sys.argv[1]);"
          "import run_case as r; print(r.content_fingerprint(r.resolve_case('027'),'codex_cli')[0])")
    out=subprocess.check_output([sys.executable,'-I','-B','-c',code,str(case.parent)],cwd=case.parent,text=True).strip()
    need(re.fullmatch(r'[0-9a-f]{64}',out),'unexpected runtime fingerprint')
    return out

def migrate(old_pack,new_pack):
    oc=safe(Path(old_pack)/REL);nc=safe(Path(new_pack)/REL)
    need(oc!=nc and oc not in nc.parents and nc not in oc.parents,'source and destination overlap')
    r=oc/'runs'/RUN;dst=nc/'runs'/RUN
    need(not (nc/'freeze.json').exists() and not dst.exists() and not (nc/'usage_ledger.jsonl').exists(),'destination not fresh')
    need(not (oc/'freeze.json').exists() and not (r/'.step-checkpoint').exists() and not (r/'inflight_request.json').exists(),'source is frozen or has active/unrestored step')
    summ=data(r/'summary.json'); prog=data(r/'progress.json'); orig=data(r/'run_config.json')
    oldfp=fp(oc);newfp=fp(nc)
    identity=dict(case='027_Chiu',candidate=None,profile='reference',mock=False,seed=7,
                  transport='codex_cli',content_fingerprint=oldfp,execution_protocol='declared-four-round-v1')
    need(orig==identity and oldfp!=newfp,'unexpected source run identity or unchanged recovery revision')
    need(summ.get('status')=='paused' and summ.get('journal_ok') is True and summ.get('content_fingerprint')==oldfp
         and prog.get('completed_steps')==2 and RULE in str(summ.get('error')),'not the reported paused step')
    ledger=raw(oc/'usage_ledger.jsonl')
    lm={}
    for line in ledger.splitlines():
        if not line.strip():continue
        e=json.loads(line)
        if e.get('run_id')==RUN and e.get('ok') is True:
            k=(e['request_hash'],e['attempt'])
            need(k not in lm,'duplicate successful usage receipt')
            lm[k]=e
    cache={};io=safe(r/'model_io.jsonl')
    endpoint=os.environ.get('PACKY_BASE_URL','https://cf.api.fan/v1').rstrip('/')
    rejected=None; receipts={}
    with io.open(encoding='utf-8') as f:
        for line in f:
            if not line.strip(): continue
            row=json.loads(line)
            if 'response' not in row:continue
            h=row['request_hash']; slot=row['slot']
            match=re.fullmatch(r'step-(\d+)/(\d+)',slot)
            need(match is not None,'unrecognized successful request slot '+slot)
            pos=tuple(map(int,match.groups()))
            need(pos<=(2,2) and pos[1]>0,'source has advanced beyond reported pause')
            need(h not in receipts.values() and pos not in receipts,'duplicate successful request in source')
            body=row['request']; response=row['response']
            need(row['provider']=='packy' and h==sha(canon(dict(transport='codex_cli',endpoint=endpoint,slot=slot,body=body))),'native request hash does not match body / transport / endpoint')
            cached=raw(r/'call_cache'/(h+'.json')); parsed=json.loads(cached);rec=parsed['record'];identity_obs=response['model_identity']
            need(parsed['request_hash']==h and parsed['response']==response and rec['ok'] is True and
                 (rec['request_hash'],rec['slot'],rec['role'],rec['model'],rec['provider'],rec['transport'])==
                 (h,slot,row['role'],body['model'],'packy','codex_cli') and identity_obs['requested_model']==body['model'] and
                 rec['model_identity_match']==identity_obs['match'] and rec['reported_model']==identity_obs['reported_model'],'mismatched model, response or receipt')
            spent=lm.get((h,rec['attempt']),{})
            need(all(k in spent and spent[k]==v for k,v in rec.items()),'record does not match usage ledger')
            receipts[pos]=h
            if pos==(2,2):
                need(h.startswith(TARGET) and row['role']=='R_JUDGE','not the known rejected reply')
                ask=json.loads(body['input']); ans=json.loads(response['text'])
                need(ask['action']=='rule_motion' and ask['actual_motion']['target']=='preclusion'
                     and ans['decision']=='grant' and ans['withheld_routes']==[] and sorted(x['doc_id'] for x in ans['source_limits'])==['D02','D03','D27']
                     and all(x['decision']=='limited_context' for x in ans['source_limits']),'wrong original motion or disputed restrictions')
                rejected={'request_hash':h,'cache_sha256':sha(cached),'slot':slot}
            else:
                cache[h]=cached
    need(rejected and (2,1) in receipts,'missing rejected ruling or preceding call')
    need(not any(x.relative_to(r/'call_cache').as_posix() not in {v+'.json' for v in receipts.values()} for x in (r/'call_cache').glob('*.json')),'cache has an unjournaled response')
    (dst/'call_cache').mkdir(parents=True)
    (dst/'run_config.json').write_bytes(canon({**orig,'content_fingerprint':newfp}))
    (nc/'usage_ledger.jsonl').write_bytes(ledger)
    for h, b in cache.items():(dst/'call_cache'/(h+'.json')).write_bytes(b)
    return {'source_fingerprint':oldfp,'new_fingerprint':newfp,'original_run':str(r),'original_receipt_not_imported':rejected,
            'imported_request_hashes':list(cache),'imported_cache_count':len(cache),'previous_usage_ledger_sha256':sha(ledger),
            'source_completed_steps':prog['completed_steps'],'state_transfer':'none; new run from step 0; native exact-key cache re-use only',
            'source_event_file_sha256':sha(raw(r/'author_events.jsonl'))}
