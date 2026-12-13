"""027: one rejected, unfiled R_JUDGE rule_alternative may be reconsidered by that same judge.
No provider credentials, account-state changes, network calls or writes in diagnose()/eligible().
install the worker hook only after the existing coordinator's ordinary native account/stop/lock gates.
"""
from __future__ import annotations
import contextvars, hashlib, importlib, json, os, re
from pathlib import Path

VERSION='027-same-judge-alternative-v1'
REASON='A submitted alternative needs actual admitted support; a reasoned withholding need not invent facts.'
ROLE='R_JUDGE'; ACTION='rule_alternative'; MODEL='gpt-6.1-sol'; RUN='seed_r1'; SEED_RUNS=('seed_r1','seed_r2')
STAGE='r4_theory_conference'; C='027'; REVIEW='alternative_evidence_review_v1'
ALTS={'voluntary_heat','imperfect_self','imperfect_other','involuntary_manslaughter'}
BASE_SCHEMA={'type':'object','properties':{'decision':{'type':'string','enum':['submit','withhold']},'fact_ids':{'type':'array','items':{'type':'string'}},'reason':{'type':'string'}},'required':['decision','fact_ids','reason'],'additionalProperties':False}
CAP=32*1024*1024
class Invalid(ValueError):pass
def need(v,msg):
    if not v:raise Invalid(msg)
def canon(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def digest(x):return hashlib.sha256(canon(x).encode()).hexdigest()
def plain(p):
    need(p==p.resolve() and p.is_file(),'bound local file missing/redirected: '+p.name)
    return p
def read(p,cap=8<<20):
    with plain(p).open('rb') as f:b=f.read(cap+1)
    need(len(b)<=cap,'metadata too large: '+p.name)
    return json.loads(b)
def last(p,cap):
    # Read the last record only, even when the request history is several GiB.
    with plain(p).open('rb') as f:
        f.seek(0,2);end=f.tell();width=min(end,8192)
        while width:
            f.seek(end-width);data=f.read(width).rstrip(b'\r\n')
            off=data.rfind(b'\n')
            if off>=0 or end==width and len(data)<=cap:
                row=data[off+1:];need(bool(row) and len(row)<=cap,'last record empty or oversized')
                return json.loads(row)
            need(width<min(cap+2,end),'last record oversized');width=min(end,cap+2,width*2)
    raise Invalid('empty history')
def counts(ids,eligible):
    ok=isinstance(ids,list) and all(isinstance(k,str) for k in ids)
    return {'invalid_list':not ok,'unknown':len(set(ids)-set(eligible)) if ok else None,
            'duplicates':len(ids)-len(set(ids)) if ok else None,'empty':not bool(ids)}
def allowed(ctx):
    need(isinstance(ctx,dict) and isinstance(ctx.get('current_evidence'),list),'missing original judicial admitted record')
    facts=ctx['current_evidence']
    need(all(isinstance(r,dict) and all(isinstance(r.get(k),str) for k in ('fact_id','use','charge_id')) for r in facts),'malformed native judicial evidence rows')
    return sorted({r['fact_id'] for r in facts if r['charge_id']=='C01' and r['use']=='reported_trial_account'})
def why_rejected(proposed,ids):
    need(isinstance(proposed,dict) and set(proposed)=={'decision','fact_ids','reason'} and proposed['decision'] in ('submit','withhold') and isinstance(proposed['reason'],str) and proposed['reason'].strip(),'invalid original judicial proposal shape')
    d=counts(proposed['fact_ids'],ids)
    return bool(d['invalid_list'] or d['unknown'] or d['duplicates'] or (d['empty'] and proposed['decision']=='submit'))
def identity(key,slot,body,record,cache):
    import credentials
    need(isinstance(key,str) and re.fullmatch(r'[0-9a-f]{64}',key) and isinstance(slot,str),'invalid request identity')
    need(body['model']==MODEL and digest(dict(transport='codex_cli',endpoint=credentials.PACKY,slot=slot,body=body))==key,'cannot reproduce native same-judge request identity')
    for k,v in {'request_hash':key,'provider':'packy','model':MODEL,'transport':'codex_cli','role':ROLE,'slot':slot,'ok':True}.items():
        need(record.get(k)==v and cache['record'].get(k)==v,'cache/attempt does not identify the same judge')
    need(cache.get('request_hash')==key and cache['record']==record,'cache/attempt mismatch')
    return json.loads(cache['response']['text'])
def inspect_run(run,summary,progress):
    need(summary.get('candidate')=='ark' and run.name in SEED_RUNS and summary.get('run')==run.name and summary.get('profile') is None and summary.get('mock') is False and summary.get('transport')=='codex_cli' and summary.get('case_id')=='CA-PILOT-027' and summary.get('journal_ok') is True,'formal native run identity mismatch')
    need(summary.get('error')==progress.get('error')==REASON and summary.get('stage')==progress.get('stage')==STAGE and summary.get('status')==progress.get('status')=='paused' and type(progress.get('completed_steps')) is int,'no matching restored stage')
    a=last(run/'call_attempts.jsonl',131072); key=a.get('request_hash');slot=a.get('slot')
    need(isinstance(key,str) and re.fullmatch('[a-f0-9]{64}',key) and isinstance(slot,str) and re.fullmatch('step-'+str(progress['completed_steps'])+r'/[1-9][0-9]*',slot),'last attempt is not this restored step')
    c=read(run/'call_cache'/(key+'.json'))
    io=last(run/'model_io.jsonl',CAP)
    need(io.get('request_hash')==key and io.get('slot')==slot and io.get('role')==ROLE and io.get('provider')=='packy' and io.get('response')==c['response'],'last model journal does not match cached judge response')
    body=io['request'];proposal=identity(key,slot,body,a,c)
    ctx=json.loads(body['input']);target=ctx.get('target')
    need(ctx.get('action')==ACTION and ctx.get('stage')==STAGE and target in ALTS and ctx.get('proposed_alternative')==target and body['text']['format']['schema']==BASE_SCHEMA,'another judicial task or target')
    ids=allowed(ctx);need(why_rejected(proposal,ids),'original proposal does not reproduce this citation failure')
    return dict(case=C,run=run.name,role=ROLE,model=MODEL,stage=STAGE,target=target,slot=slot,request=key,
                proposal_digest=digest(proposal),context_digest=digest(ctx),eligible_count=len(ids),
                eligible_digest=digest(ids),decision=proposal['decision'],citation_issues=counts(proposal['fact_ids'],ids))
def diagnose(home,supervisor=None):
    import jurybridge as jb,juryfix
    result=dict(case=C,protocol=VERSION,eligible=False,model_calls=0,modified=False)
    try:
        h=Path(home).resolve();juryfix.install()
        _,anc,pack,case=jb.paths(h,C);jb.bind(C,anc,pack,case);jb.no_stops(C,anc,case)
        sup=read(pack/'supervisor/027.json')
        need(supervisor is None or all(supervisor.get(k)==sup.get(k) for k in ('case','state','during','run','time','reason')),'supervisor changed')
        need(sup.get('case')==C and sup.get('state')=='paused' and sup.get('run') in SEED_RUNS and sup.get('during')=='court_start_or_resume' and sup.get('reason')==REASON,'not the exact formal court pause')
        run=case/'runs'/sup['run']
        cfg=read(run/'run_config.json');sm=read(run/'summary.json',CAP);pr=read(run/'progress.json');freeze=read(case/'freeze.json')
        fp=cfg.get('content_fingerprint');need(isinstance(fp,str) and re.fullmatch('[a-f0-9]{64}',fp) and cfg.get('case')==case.name and cfg.get('profile') is None and cfg.get('candidate')=='ark' and cfg.get('mock') is False and cfg.get('transport')=='codex_cli' and freeze.get('mock') is False and freeze.get('content_fingerprint')==sm.get('content_fingerprint')==fp,'frozen case/run identity mismatch')
        result.update(inspect_run(run,sm,pr))
        need(sup==read(pack/'supervisor/027.json'),'supervisor changed during probe')
        result.update(eligible=True,status='verified_rejected_judge_alternative')
    except (OSError,ValueError,KeyError,RuntimeError,TypeError,AttributeError,IndexError) as e:
        result.update(status='not_ready',reason=str(e)[:160] if isinstance(e,Invalid) else type(e).__name__)
    return result
def eligible(home,supervisor):
    return bool(diagnose(home,supervisor).get('eligible'))
def prepare_review(ctx,proposal,ids,attempt,previous=()):
    # The complete original judge-visible context remains. Do not add missing sources, assign decisions or rank facts.
    import copy
    extra=dict(ctx)
    extra['valid_fact_ids_for_this_alternative']=list(ids)
    extra['unfiled_proposals']=[proposal,*previous]
    extra['validation_notice']=('Review your own unfiled ruling for this same alternative. Decide independently whether to submit or withhold and give your own English reason. Cite only distinct IDs from valid_fact_ids_for_this_alternative, drawn from C01 admitted reported trial accounts in the original record. A submission needs actual nonempty support. A reasoned withholding can have no citations. Eligibility alone does not prove support. Do not invent evidence or assume an outcome.')
    schema=copy.deepcopy(BASE_SCHEMA)
    if ids:schema['properties']['fact_ids']['items']={'type':'string','enum':list(ids)}
    else:schema['properties']['fact_ids']['maxItems']=0
    return extra,schema

def hook(rt,case,anchor):
    from engine import llm
    from engine.case027 import live_trial as live,profiles,access,court
    import credentials,wireextra
    rt=Path(rt).resolve();case=Path(case).resolve()
    need(anchor.get('eligible') and anchor.get('role')==ROLE and anchor.get('run') in SEED_RUNS,'no verified offline anchor')
    for m in (live,profiles,access,court):
        expected=rt/'engine/case027'/(m.__name__.split('.')[-1]+'.py')
        need(Path(m.__file__).resolve()==plain(expected),'unexpected case module origin')
    need(hashlib.sha256(plain(rt/'engine/case027/court.py').read_bytes()).hexdigest()=='136698b8d09f407dab4a76398ad24a500f75866c6f9cde2934db9c25fdfa5cf9','native validator changed')
    old=live.ModelTrial.call;origjson=llm.ResponsesBackend.json_call
    cap=contextvars.ContextVar('alternative-review-capture',default=None); activated=False
    def tap(b,instructions,input_text,schema,schema_name='out',role='',tag=''):
        # The interrupted step is local replay up to and including the exact rejected request.
        # An unexpected changed request in those slots must not become a fresh charged call or a new legal action.
        L=b.ledger;run=Path(L.run_dir).absolute();anchor_context,no=anchor['slot'].split('/')
        if not activated and run==case/'runs'/anchor['run'] and L.context==anchor_context:
            next_slot=f'{L.context}/{L.ordinal+1}'
            need(L.ordinal+1<=int(no),'replay passed the missing original judge anchor')
            body={'model':b.model,'instructions':instructions,'input':input_text,'reasoning':{'effort':b.effort},'max_output_tokens':b.max_output_tokens}
            if b.transport=='codex_cli' or b.store is False:body['store']=False
            if schema is not None:body['text']={'format':{'type':'json_schema','name':schema_name,'schema':schema,'strict':True}}
            k=digest(dict(transport=b.transport,endpoint=b.base,slot=next_slot,body=body))
            need(plain(run/'call_cache'/(k+'.json')).is_file(),'missing original step cache')
            if next_slot==anchor['slot']:need(k==anchor['request'] and role==ROLE and tag==ACTION,'refusing an unbound proposal before dispatch')
        rv=origjson(b,instructions,input_text,schema,schema_name,role,tag)
        v=cap.get()
        if v is not None and role==ROLE and tag==v['tag']:
            need('seen' not in v and b.provider=='packy' and b.model==MODEL and b.transport=='codex_cli' and b.base==credentials.PACKY,'review provider, model or route changed')
            L=b.ledger;slot=f'{L.context}/{L.ordinal}';body={'model':b.model,'instructions':instructions,'input':input_text,'reasoning':{'effort':b.effort},'max_output_tokens':b.max_output_tokens,'store':False,'text':{'format':{'type':'json_schema','name':schema_name,'schema':schema,'strict':True}}}
            key=digest(dict(transport=b.transport,endpoint=b.base,slot=slot,body=body))
            v['seen']=(b,L,slot,key,json.loads(input_text),schema,rv)
        return rv
    def receipt(run,doc):
        area=run/'judge_alternative_review_v1';p=area/(digest(doc)+'.json')
        need(p==p.resolve(),'redirected recovery receipt')
        wireextra.write_once(p,(canon(doc)+'\n').encode())
    def call(tr,role,action,target=None,**fields):
        nonlocal activated
        rd=Path(tr.backend.ledger.run_dir).absolute() if role==ROLE and action==ACTION else None
        if role!=ROLE or action!=ACTION or tr.court.stage.get('stage_id')!=STAGE or rd.parent!=case/'runs' or rd.name not in SEED_RUNS:
            return old(tr,role,action,target,**fields)
        head=tr.court.s['head'];c={ 'tag':ACTION };token=cap.set(c)
        try:
            try:return old(tr,role,action,target,**fields)
            except access.AccessRejected as ex:
                if str(ex)!=REASON:raise
        finally:cap.reset(token)
        need('seen' in c,'missing rejected judge request');b,L,slot,key,ctx,schema,proposal=c['seen'];run=Path(L.run_dir)
        first=not activated
        if first:
            need((run.name,str(key),slot,target,digest(proposal),digest(ctx))==(anchor['run'],anchor['request'],anchor['slot'],anchor['target'],anchor['proposal_digest'],anchor['context_digest']),'refusing an unbound proposal')
        original=read(run/'call_cache'/(key+'.json'));r=original['record']
        need(original.get('request_hash')==key and json.loads(original['response']['text'])==proposal and all(r.get(k)==v for k,v in {'request_hash':key,'provider':'packy','model':MODEL,'transport':'codex_cli','role':ROLE,'slot':slot,'ok':True}.items()),'original rejected judge cache mismatch')
        need(Path(L.path).absolute().parent==case and run==rd and schema==BASE_SCHEMA and target in ALTS and ctx.get('action')==ACTION and ctx.get('target')==ctx.get('proposed_alternative')==target and ctx.get('stage')==STAGE,'cannot bind native backend/role')
        current=tr.court
        def unchanged():
            return (current.s['head']==head and current.s['verdict'] is None and current.stage['stage_id']==STAGE and target not in current.s['mitigation'] and tr.view(ROLE)==ctx.get('view') and current.jury_evidence()==ctx.get('current_evidence') and current.s['source_orders']==ctx.get('source_orders'))
        ids=allowed(ctx);need(unchanged() and (not first or digest(ids)==anchor['eligible_digest']) and why_rejected(proposal,ids),'ruling already committed or actual supports changed')
        activated=True
        rec={'protocol':VERSION,'run':run.name,'case':C,'original_request':key,'target':target,'stage':STAGE,'role':ROLE,'model':MODEL,'source_head':head,'eligible_digest':digest(ids),'eligible_count':len(ids),'original_proposal_digest':digest(proposal)}
        receipt(run,dict(rec,state='original_rejection_reproduced'))
        original_slot=L.context,L.ordinal; previous=[]
        try:
            for i in (1,2):
                need(unchanged(),'original judge-visible record changed')
                extra,ns=prepare_review(ctx,proposal,ids,i,previous)
                L.set_context(f'judge-alternative-review-v1-{key}-{i}')
                catch={'tag':REVIEW};t=cap.set(catch)
                try:answer=tr.ask(ROLE,REVIEW,extra,ns)
                finally:cap.reset(t)
                need('seen' in catch,'missing same-judge repair call')
                rb,rl,ss,rr,cctx,csch,raw=catch['seen']
                need(rb is b and rl is L and cctx==extra and csch==ns and raw==answer and unchanged(),'review provenance or unchanged-record check failed')
                cache=read(run/'call_cache'/(rr+'.json'))
                need(cache.get('request_hash')==rr and json.loads(cache['response']['text'])==answer and all(cache['record'].get(k)==v for k,v in {'request_hash':rr,'role':ROLE,'slot':ss,'model':MODEL,'transport':'codex_cli','provider':'packy','ok':True}.items()),'repair receipt is not bound to this judge')
                attempt=dict(rec,attempt=i,review_slot=ss,review_request=rr)
                try:result=profiles.DevelopmentTrial.call(tr,role,action,target,**{**fields,**answer})
                except access.AccessRejected as ex:
                    if str(ex)!=REASON:raise
                    receipt(run,dict(attempt,state='rejected_by_native_validator'))
                    previous.append(answer);continue
                receipt(run,dict(attempt,state='native_action_accepted',result_digest=digest(result)))
                print('[027] same judge reconsidered the unfiled alternative; native validator accepted '+rr[:12],flush=True)
                return result
            raise Invalid('027 judge alternative unresolved after two distinct native validation attempts; no ruling accepted')
        finally:L.context,L.ordinal=original_slot
    llm.ResponsesBackend.json_call=tap;live.ModelTrial.call=call
    def undo():llm.ResponsesBackend.json_call=origjson;live.ModelTrial.call=old
    return undo
def attach(home,rt,case):
    import jurybridge as jb
    case=Path(case).resolve();rt=Path(rt).resolve()
    if case.name!='027_Chiu':return None
    d=diagnose(home)
    if not d['eligible']:return None
    _,anc,pack,registered=jb.paths(Path(home),C)
    need(case==registered and rt==registered.parent,'refusing unregistered runtime')
    release=jb.read(pack/'release.json')['files']
    for name in ['live_trial','court','profiles','engine','access','primitives','interactive']:
        src=plain(rt/'engine/case027'/(name+'.py'))
        need(jb.sha(src)==release[src.relative_to(pack).as_posix()],'native package source mismatch')
    return hook(rt,case,d)
