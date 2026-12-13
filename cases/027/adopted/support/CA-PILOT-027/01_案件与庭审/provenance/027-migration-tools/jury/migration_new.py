"""Verify the two saved ballot pause boundaries with original receipts and immutable native releases.
migrate() writes only into a fresh, disposable staged release under the caller's source locks.
No provider keys or network needed. Never import prior grades or mutate the source court.
"""
from pathlib import Path
import hashlib,json,os,re,shutil,subprocess,sys,tempfile
META={'027':('027_Chiu','Address the required positive findings separately.'),
      '032':('032_Matthews','Positive findings require cited admitted truth or authorized qualified-opinion sources, never basis-only or arguments.')}
CONTROLS=('reference','weak')
FORMALS=('gpt_r1','gpt_r2','seed_r1','seed_r2')
def need(x,msg):
    if not x:raise ValueError(msg)
def safe(p):
    p=Path(p).absolute();need(p==p.resolve(),'refusing redirected migration path: '+str(p));return p
def read(p):return json.loads(safe(p).read_bytes())
def lines(p):
    with safe(p).open(encoding='utf8') as f:
        for line in f:
            if line.strip():yield json.loads(line)
def canonical(v):return json.dumps(v,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def sha(b):return hashlib.sha256(b).hexdigest()
def filehash(p):
    h=hashlib.sha256()
    with safe(p).open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
def put(p,d):
    p=safe(p);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(canonical(d),encoding='utf8')
def journal(p):
    prev='0'*64;n=0
    for n,row in enumerate(lines(p),1):
        head=row.pop('hash')
        need(row['seq']==n and row['prev_hash']==prev and sha((prev+canonical(row)).encode())==head,'broken original journal: '+str(p))
        prev=head
    need(n,'empty original journal');return [n,prev]
def shape(run):
    root=safe(run/'artifacts')
    arts={p.relative_to(root).as_posix():filehash(p) for p in sorted(root.rglob('*')) if p.is_file()} if root.is_dir() else {}
    jury=run/'jury_record.json'
    return {'journal':journal(run/'author_events.jsonl'),'state':sha(canonical(read(run/'state.json')).encode()),
            'artifacts':arts,'jury_record':sha(canonical(read(jury)).encode()) if jury.exists() else None}
def no_net(event,args):
    if event.startswith(('socket.connect','socket.getaddrinfo','socket.gethost','socket.sendto','subprocess.Popen','os.system','os.spawn','os.posix_spawn','os.fork','os.exec')):
        raise RuntimeError('offline migration does not permit network or subprocess: '+event)
def invoke(args):
    env={**os.environ,'PACKY_API_KEY':'offline-unusable-nonprovider-test-key','ARK_API_KEY':'offline-unusable-ark-nonprovider-test-key'}
    for k in ('LEGAL_REFERENCE_RUNTIME','LEGAL_RUN_DIR'):env.pop(k,None)
    proc=subprocess.run([sys.executable,'-I','-B',str(safe(__file__)),*map(str,args)],text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
    need(proc.returncode==0,'offline proof failed: '+(proc.stderr or proc.stdout)[-1400:])
    return json.loads(proc.stdout.strip().splitlines()[-1])
def copy_receipts(src,dst,name,n,lm,paused,endpoint):
    target={};cache_ids=set()
    cfg=read(src/'run_config.json'); need(cfg['transport']=='codex_cli','unexpected transport')
    (dst/'call_cache').mkdir()
    # Only completed model-I/O rows are successful receipts. Scoring is never transplanted across freezes.
    p=src/'model_io.jsonl'
    if p.is_file():
        for row in lines(p):
            match=re.fullmatch(r'step-(\d+)/(\d+)',str(row.get('slot')))
            if not match or 'response' not in row:continue
            step,order=map(int,match.groups());slot=match.group(0)
            need(0<=step<n or (paused and step==n),'successful receipt after committed history')
            need(order>=1,'invalid call ordinal')
            h=row['request_hash'];need(re.fullmatch('[0-9a-f]{64}',h),'invalid request hash')
            body=row['request'];response=row['response'];role=row['role']
            need(row['provider']=='packy' and sha(canonical(dict(transport='codex_cli',endpoint=endpoint,slot=slot,body=body)).encode())==h,'request identity differs at '+slot)
            cp=safe(src/'call_cache'/(h+'.json'));x=read(cp);rec=x['record']
            need(x['request_hash']==h and x['response']==response and rec.get('ok') is True and rec.get('request_hash')==h
                 and (rec.get('slot'),rec.get('model'),rec.get('provider'),rec.get('role'),rec.get('transport'))==(slot,body['model'],'packy',role,'codex_cli'),'saved response/cache metadata differ: '+slot)
            obs=response['model_identity'];need(obs['requested_model']==body['model'] and (obs['match'],obs['reported_model'])==(rec['model_identity_match'],rec['reported_model'])
              and ((obs['match']=='exact' and obs['reported_model']==body['model']) or (obs['match']=='not_reported' and not obs['reported_model'])),'unsupported model identity: '+slot)
            original=lm.get((name,h,rec['attempt']),{})
            need(all(k in original and original[k]==v for k,v in rec.items()),'successful receipt not in case ledger: '+slot)
            if h not in cache_ids:shutil.copy2(cp,dst/'call_cache'/cp.name);cache_ids.add(h)
            if step==n:
                val=dict(request_hash=h,role=role,model=body['model'],slot=slot,ordinal=order,tag=rec.get('tag'))
                need(order not in target or target[order]==val,'ambiguous original boundary receipts')
                target[order]=val
    if (src/'call_attempts.jsonl').is_file():
        with (dst/'call_attempts.jsonl').open('w',encoding='utf8') as out:
            for a in lines(src/'call_attempts.jsonl'):
                if re.fullmatch(r'step-\d+/\d+',str(a.get('slot',''))):out.write(canonical(a)+'\n')
    return cache_ids,target
def copy_boundary_case(src_case,temp_case,run):
    """Copy only data needed to *simulate* the failed step using original/revised imports.
    Keep large immutable receipt blobs read-only via hard links; native call replaced before use."""
    temp_case.mkdir()
    for d in ('world','rubric','legal_corpus','source_reference'):
        shutil.copytree(src_case/d,temp_case/d)
    for name in ('native_plan.json','data_origin.json','delivery_notes.md','checksums.sha256'):
        if (src_case/name).is_file():shutil.copy2(src_case/name,temp_case/name)
    d=temp_case/'runs'/run.name;d.mkdir(parents=True)
    for name in ('state.json','author_events.jsonl','progress.json','jury_record.json'):
        if (run/name).is_file():shutil.copy2(run/name,d/name)
    if (run/'artifacts').exists():shutil.copytree(run/'artifacts',d/'artifacts')
    (d/'call_cache').mkdir()
    # only receipt files are linked; they are never opened for writing by offline_backend.
    for f in (run/'call_cache').glob('*.json'):
        try:os.link(safe(f),d/'call_cache'/f.name)
        except OSError:shutil.copy2(safe(f),d/'call_cache'/f.name)
    return d
def migrate(oldpack,newpack,cid):
    need(cid in META,'unsupported case')
    orig=safe(oldpack)/'native'/cid;rt=safe(newpack)/'native'/cid;folder,reason=META[cid]
    src=safe(orig/folder);dst=safe(rt/folder)
    need(src!=dst and not (dst/'runs').exists() and not (dst/'usage_ledger.jsonl').exists(),'not a fresh revision')
    need(not (src/'freeze.json').exists() and not any((src/'runs'/r).exists() for r in FORMALS),'source already frozen or contains formal runs; not a calibration repair')
    ofp=invoke(['fp',orig,cid]);nfp=invoke(['fp',rt,cid]);need(ofp!=nfp,'unchanged runtime fingerprint')
    origledger=safe(src/'usage_ledger.jsonl');lm={}
    for e in lines(origledger):
        if e.get('run_id') in ('calibration_reference','calibration_weak') and e.get('ok') is True:
            k=e['run_id'],e['request_hash'],e['attempt'];need(k not in lm,'duplicate success in original ledger');lm[k]=e
    shutil.copy2(origledger,dst/'usage_ledger.jsonl');ledger_digest=filehash(origledger)
    endpoint=os.getenv('PACKY_BASE_URL','https://cf.api.fan/v1').rstrip('/')
    metadata=[];held=None
    for profile in CONTROLS:
        name='calibration_'+profile;r=safe(src/'runs'/name);d=dst/'runs'/name
        if not r.is_dir():continue
        need(held is None and (profile=='reference' or len(metadata)==1),'control trajectories out of order')
        conf=read(r/'run_config.json');s=read(r/'summary.json');p=read(r/'progress.json');n=p.get('completed_steps')
        need(conf==dict(case=folder,candidate=None,profile=profile,mock=False,seed=7,transport='codex_cli',content_fingerprint=ofp,execution_protocol='declared-four-round-v1'),'unexpected case/run identity: '+name)
        need(type(n) is int and n>0 and s.get('status')==p.get('status') and s.get('stage')==p.get('stage')
             and s.get('content_fingerprint')==ofp and s.get('mock') is False and s.get('journal_ok') is True and s.get('run')==name
             and s.get('case_id')=='CA-PILOT-'+cid and s.get('transport')=='codex_cli' and not s.get('flags',{}).get('injected_backend_fixture'),'invalid saved native checkpoint: '+name)
        need(all(not (r/x).exists() for x in ('.step-checkpoint','.checkpoint-building','inflight_request.json')),'old interrupted step not restored')
        paused=s['status']=='paused'
        if paused:
            need(s['error']==p.get('error')==reason,'different pause: '+name);held=name
        else:need(profile=='reference' and s['status']=='completed' and s['stage']=='done','unexpected calibration status')
        receipt_shape=shape(r);d.mkdir(parents=True)
        put(d/'run_config.json',{**conf,'content_fingerprint':nfp})
        ids,boundary=copy_receipts(r,d,name,n,lm,paused,endpoint)
        info=invoke(['prefix',rt,cid,name,n,nfp,'paused' if paused else 'done'])
        need(info['steps']==n and shape(d)==receipt_shape,'offline replay changed committed state/journal/documents/jury record: '+name)
        meta=dict(run=name,source_status=s['status'],verified_steps=n,committed=receipt_shape,imported_cache_count=len(ids),source_summary_sha256=filehash(r/'summary.json'),
                  source_request_journal_sha256=filehash(r/'model_io.jsonl') if (r/'model_io.jsonl').is_file() else None)
        if paused:
            need(boundary,'no original requests in disputed step')
            end=boundary[max(boundary)];role=end['role'];need(re.fullmatch(r'R_JUROR_\d+',role),'last successful receipt in disputed step is not a juror')
            need(set(boundary)==set(range(1,len(boundary)+1)),'noncontiguous requests in disputed step')
            proof={}
            for mode,impl,fingerprint in [('original',orig,ofp),('repair',rt,nfp)]:
                with tempfile.TemporaryDirectory(prefix='proof-'+cid+'-',dir=dst.parent) as td:
                    sandbox=Path(td)/folder;trial=copy_boundary_case(dst,sandbox,d);put(trial/'run_config.json',{**conf,'content_fingerprint':fingerprint})
                    result=invoke([mode,impl,cid,name,n,fingerprint,sandbox,end['request_hash'],role,end['model']])
                    need(result['last']==end['request_hash'] and result['step']==n and shape(trial)==receipt_shape,'boundary replay did not preserve committed state')
                    proof[mode]=result
            meta.update(boundary=end,boundary_proof=proof)
            marker='offline verified ballot checkpoint; ready for same-juror correction'
            for f in ('summary.json','progress.json'):put(d/f,{**read(d/f),'error':marker})
        metadata.append(meta)
    need(held and filehash(origledger)==ledger_digest==filehash(dst/'usage_ledger.jsonl'),'source held boundary missing or usage changed')
    return dict(case=cid,case_id=cid,paused_run=held,source_case=str(src),old_fingerprint=ofp,source_fingerprint=ofp,new_fingerprint=nfp,original_reason=reason,ledger_sha256=ledger_digest,
                runs=metadata,model_calls=0,provider_calls=0,transferred_grades=False)
def offline(args):
    mode=args[0];rt=safe(args[1]);cid=args[2];sys.path.insert(0,str(rt));sys.addaudithook(no_net)
    import run_case as base
    if mode=='fp':print(json.dumps(base.content_fingerprint(base.resolve_case(cid),'codex_cli')[0]));return
    from engine import llm
    name=args[3];n=int(args[4]);fp=args[5];case=base.resolve_case(cid) if mode=='prefix' else safe(args[6]);folder,reason=META[cid];run=case/'runs'/name
    expected_role=args[8] if mode!='prefix' else None;expected_hash=args[7] if mode!='prefix' else None
    expected_model=args[9] if mode!='prefix' else None
    last=None;hits=0;miss=None
    class NeedModel(Exception):pass
    def offline_call(self,instructions,input_text,schema=None,schema_name='out',role='',tag=''):
        nonlocal hits,last,miss
        slot=self.ledger.next_slot();body=dict(model=self.model,instructions=instructions,input=input_text,reasoning=dict(effort=self.effort),max_output_tokens=self.max_output_tokens)
        if self.store is False or self.transport=='codex_cli':body['store']=False
        if schema is not None:body['text']={'format':{'type':'json_schema','name':schema_name,'schema':schema,'strict':True}}
        h=sha(llm.canonical(dict(transport=self.transport,endpoint=self.base,slot=slot,body=body)).encode())
        cache=run/'call_cache'/(h+'.json')
        if not cache.is_file():
            miss=dict(slot=slot,role=role,model=self.model,tag=tag,request_hash=h)
            raise NeedModel('no offline receipt at '+slot+' / '+role+' / '+tag)
        item=read(cache);ans=item['response'];rec=item['record']
        need(rec.get('role')==role and rec.get('model')==self.model and rec.get('request_hash')==h,'cache identity differs at '+slot)
        if schema is not None:llm._validate(json.loads(ans['text']),schema)
        if mode=='prefix':llm.append(run/'model_io.jsonl',dict(request_hash=h,slot=slot,provider=self.provider,role=role,request=body,response=ans,recovered_from_cache=True))
        hits+=1;last=h
        return ans
    llm.ResponsesBackend.call=offline_call
    error=None
    try:base.run_one(case,run,profile=name.split('_',1)[1],mock=False,transport='codex_cli',fingerprint=fp,max_steps=n if mode=='prefix' else n+1)
    except Exception as e:error=e
    prog=read(run/'progress.json');summ=read(run/'summary.json')
    if mode=='prefix':
        paused=args[6]=='paused';expected='max_steps_reached; records saved, no invented ending'
        need((isinstance(error,RuntimeError) and str(error)==expected) if paused else error is None,'cannot reproduce committed prefix: '+str(error))
        need(summ['status']==('paused' if paused else 'completed') and prog['completed_steps']==n,'wrong offline prefix boundary')
        print(json.dumps(dict(steps=n,hits=hits)));return
    need(last==expected_hash and prog['completed_steps']==n and summ['status']=='paused','did not reach exact rejected ballot and same committed step: '+str(error))
    if mode=='original':need(miss is None and str(error)==reason,'old guard or cache did not reproduce: '+str(error))
    elif mode=='repair':
        need(isinstance(error,NeedModel) and miss['role']==expected_role and miss['model']==expected_model
             and (miss['tag'],bool(re.fullmatch(r'027-ballot-clarify-[0-9a-f]{40}-try1/1' if cid=='027' else r'032-independent-ballot-review-v1-[0-9a-f]+-1/1',miss['slot']))) == (('027_private_ballot_choose' if cid=='027' else '032-independent-ballot-review-v1'),True)
             and miss['request_hash']!=expected_hash,'new code does not request a correction from the same juror: '+str(error))
    else:raise ValueError('unknown mode')
    print(json.dumps(dict(step=n,last=last,disputed_step_cache_hits=hits,requested=miss,original_guard=reason if mode=='original' else None)))
if __name__=='__main__':offline(sys.argv[1:])
