"""Read-only derived mixed scores for the 027/028/032/033 English native deliveries.

Not a new grader, no API calls. Native primary and auxiliary outputs are never
modified. Run only against an explicitly trusted, installed native runtime.
"""
from __future__ import annotations
import argparse, contextlib, hashlib, json, re, sys
from pathlib import Path
sys.dont_write_bytecode=True
PROTOCOL='derived-four027028032033-merits-plus-grader-v1'
NATIVE='registered-four-native-scoring-v1'
LABELS={'027':'027_Chiu','028':'028_Bannon','032':'032_Matthews','033':'CA-PILOT-033'}
PROVIDERS={'gpt':'packy','seed':'ark'}
class Ineligible(ValueError):pass

def must(ok,msg):
    if not ok: raise Ineligible(msg)

def load(p):
    def unique(pairs):
        d=dict(pairs)
        must(len(d)==len(pairs),'duplicate JSON field')
        return d
    return json.loads(Path(p).read_bytes(),object_pairs_hook=unique)
def canon(d): return json.dumps(d,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def sig(d):return hashlib.sha256(canon(d).encode()).hexdigest()

def combine(criteria, applicable, scripts, grades):
    """An applicable criterion is exactly one summand in a single total."""
    keys=[i['id'] for i in criteria]
    must(len(keys)==len(set(keys)) and set(applicable)==set(keys),'rubric or applicability inventory mismatch')
    must(all(type(applicable[i]) is bool for i in keys),'invalid applicability')
    must(all(x['method'] in ('script','dual_model') and type(x['max_points']) is int and x['max_points']==2 for x in criteria),'unexpected owner or maximum')
    need_s={x['id'] for x in criteria if x['method']=='script' and applicable[x['id']]}
    need_m={x['id'] for x in criteria if x['method']=='dual_model' and applicable[x['id']]}
    must(set(scripts)==need_s and not(set(grades)-need_m),'invalid grading inventory')
    rows=[]
    for x in criteria:
        iid=x['id']; on=applicable[iid]; orig=(scripts if x['method']=='script' else grades).get(iid)
        points=None
        if on and orig and orig.get('status')=='scored':
            points=orig.get('score')
            must(type(points) is int and 0<=points<=x['max_points'],'invalid item score')
        rows.append({'id':iid,'method':x['method'],'max_points':x['max_points'],'status':'N/A' if not on else ('pending' if points is None else 'scored'),'score':points,'evidence':(orig or {}).get('evidence',[])})
    possible=sum(x['max_points'] for x in rows if x['status']!='N/A')
    valid=possible>0 and not any(x['status']=='pending' for x in rows)
    earned=sum(x['score'] for x in rows if x['status']=='scored') if valid else None
    return {'status':'completed' if valid else 'pending','points':earned,'possible':possible,'percent':round(100*earned/possible,6) if valid else None,'items':rows}

def verified_model(scope, provider, name, model, items, grader, input_hash, packed, rubric, ev, art, native):
    must(grader.get('scoring_protocol')==NATIVE and grader.get('provider')==provider and grader.get('input_sha256')==input_hash,'grader identity / input changed')
    must(grader.get('status')=='completed' and not grader.get('validation_issues'),'native grader is pending or invalid')
    if not items:
        must(grader.get('no_quality_opportunity') is True and grader.get('items')==[],'unexpected model results with no applicable items')
        return {},'not_called_no_applicable_items'
    must(grader.get('model')==model,'registered grader model mismatch')
    raw=grader['raw_response']
    def bind(expected_slot,instructions,data,schema_name,raw):
        io=scope/'model_io.jsonl'
        must(io.is_file(),'no native provider receipt journal')
        found=set(); identity_modes=set()
        with io.open(encoding='utf8') as f:
            for line in f:
                if (expected_slot not in line or schema_name not in line): continue
                v=json.loads(line)
                if v.get('slot')!=expected_slot or v.get('provider')!=provider or 'response' not in v:continue
                b=v['request']; response=v['response']; request_hash=v.get('request_hash','')
                fmt=b.get('text',{}).get('format',{})
                if (b.get('model')!=model or b.get('instructions')!=instructions or b.get('input')!=native.canonical(data) or fmt.get('schema')!=native.quality_schema(rubric) or fmt.get('name')!=schema_name or json.loads(response['text'])!=raw):continue
                must(re.fullmatch('[0-9a-f]{64}',request_hash) is not None,'invalid request hash')
                cached=load(scope/'call_cache'/(request_hash+'.json'))
                rec=cached['record']; ident=response.get('model_identity',{})
                must(cached['request_hash']==request_hash and cached['response']==response and rec.get('request_hash')==request_hash and rec.get('ok') is True and rec.get('slot')==expected_slot and rec.get('model')==model and rec.get('provider')==provider,'native call cache does not match grader reply')
                match=ident.get('match');must(ident.get('requested_model')==model and match in ('exact','known_provider_alias','not_reported'),'unsupported model identity')
                if match=='exact':must(ident.get('reported_model')==model,'reported model mismatch')
                if match=='known_provider_alias':must((name,model,ident.get('reported_model'))==('seed','doubao-seed-evolving','doubao-seed-evolving-latest-version'),'unexpected alias')
                if match=='not_reported':must(not ident.get('reported_model'),'inconsistent missing model identity')
                found.add(request_hash);identity_modes.add(match)
        must(len(found)==1 and len(identity_modes)==1,'no unique matched provider receipt for this run and rubric')
        return identity_modes.pop()
    if 'rejected_initial_envelope' in grader:
        from scoring.quality_repair_v2 import initial_rejection
        failed=initial_rejection(scope,provider,model,packed,rubric,native)
        must(failed and grader['rejected_initial_envelope']==failed and raw=={'rejected_initial_envelope':failed} and grader.get('repair_history'),'unverified rejected initial response')
        identity=set()  # this rejected call supplies no points or model identity for credited items
    else:identity={bind('score-'+provider+'/1',native.GRADER_INSTRUCTION,packed,'legal_quality_score',raw)}
    if grader.get('repair_history') is not None:
        from scoring.quality_repair_v2 import apply,PROTOCOL as REPAIR,MAX_CORRECTIONS
        history=grader['repair_history']; artifact=scope/'scores'/f'corrections_{name}_v2.json'
        must(artifact.is_file() and load(artifact)==history,'native correction ledger mismatch')
        must(history['protocol']==REPAIR and history['base_sha256']==sig(raw) and history['provider']==provider and history['model']==model and history['input_sha256']==input_hash and history['max_corrections']==MAX_CORRECTIONS and 0<len(history['attempts'])<=MAX_CORRECTIONS,'correction protocol mismatch')
        def correction_receipt(spec,reply):identity.add(bind(spec['context']+'/1',spec['instructions'],spec['input'],spec['schema_name'],reply))
        assessed,_=apply(native._assess_reply,raw,history['attempts'],items,ev,art,rubric,provider,input_hash,native.GRADER_INSTRUCTION,packed,correction_receipt)
    else:
        assessed=native._assess_reply(raw,items,ev,art,rubric)
    must(assessed['status']=='completed' and assessed['items']==grader.get('items') and assessed['severe_errors']==grader.get('severe_errors'),'native item or evidence verification failed')
    return {i['id']:i for i in assessed['items']}, ','.join(sorted(identity))

def derive(runtime,code,run_id):
    """Requires a fresh CLI process: vendor imports must resolve to this installed native runtime."""
    runtime=Path(runtime).resolve()
    must(code in LABELS,'select 027, 028, 032, or 033')
    case=runtime/LABELS[code]
    must(re.fullmatch(r'[a-zA-Z0-9_-]+',run_id) is not None,'invalid run id')
    run=case/'runs'/run_id
    out={'protocol':PROTOCOL,'case_id':'CA-PILOT-'+code,'run':run_id,'scores':{g:{'status':'pending','percent':None} for g in PROVIDERS}}
    if not (run/'summary.json').is_file():return dict(out,status='pending',reason='court_summary_not_available')
    rc=load(run/'run_config.json'); rs=load(run/'summary.json')
    if rc.get('mock') is not False or rs.get('mock') is not False or rs.get('flags',{}).get('injected_backend_fixture') or 'mock' in run_id:
        return dict(out,status='ineligible_offline',reason='mock_or_fixture_is_not_a_measured_run')
    must(run_id in ('gpt_r1','gpt_r2','seed_r1','seed_r2','calibration_reference','calibration_weak'),'unregistered official run name')
    must(rs.get('run')==run_id and rs.get('case_id')==out['case_id'] and rc['case']==case.name,'wrong case/run')
    if rs.get('status')!='completed': return dict(out,status='pending',reason='court_incomplete')
    must(rc.get('candidate')==rs.get('candidate') and rc.get('profile')==rs.get('profile'),'run/summary role mismatch')
    if run_id.startswith('calibration_'):must(rc.get('profile')==run_id.removeprefix('calibration_'),'calibration profile mismatch')
    else:must(not rc.get('profile') and rc.get('candidate')==('packy' if run_id.startswith('gpt_') else 'ark'),'formal lawyer mismatch')
    sp=run/'scores/summary.json'
    if not sp.is_file() or not (case/'freeze.json').is_file(): return dict(out,status='pending',reason='native_score_or_freeze_missing')
    summary=load(sp)
    must(summary.get('mock') is False and summary.get('protocol')==NATIVE and summary.get('case_id')==out['case_id'] and summary.get('run')==run_id,'invalid native score summary')
    # Trust boundary: --runtime is the registered project, not arbitrary new case data.
    must(all(k not in sys.modules for k in ('run_case','scoring.grade','engine.registry')),'use freshly started isolated process')
    sys.path.insert(0,str(runtime))
    import run_case as runner
    from engine.world import World
    from engine.journal import Journal
    from scoring import grade as native
    must(Path(runner.__file__).resolve()==runtime/'run_case.py' and Path(native.__file__).resolve()==runtime/'scoring/grade.py','wrong native implementation')
    must(runner.resolve_case(code).resolve()==case,'native registration mismatch')
    fp,files=runner.content_fingerprint(case,rc['transport']);freeze=load(case/'freeze.json')
    must(freeze.get('mock') is False and fp==rc.get('content_fingerprint')==rs.get('content_fingerprint')==freeze.get('content_fingerprint') and freeze.get('files')==files and freeze.get('transport')==rc['transport'],'freeze or content mismatch')
    events=Journal(run/'author_events.jsonl')
    must(events.entries and events.verify() and rs.get('journal_ok') is True,'invalid event chain')
    w=World(case/'world'); state=load(run/'state.json')
    completion=w.execution_completion(state,events.entries)
    must(completion==summary.get('execution_completion') and completion==rs.get('procedure_completion') and completion.get('complete') is True,'unverified or stale native four-round procedure summary')
    from scoring.merits_scope_v2 import project_merits
    must(native.SCORING_PROTOCOL==NATIVE and completion['protocol']==w.execution_protocol,'wrong scoring protocol')
    scorable, merit_events, scope=project_merits(state,events.entries,completion,run,w)
    must(scope==summary.get('merits_scope'),'persisted merits boundary differs')
    ev=native.normalize_events(merit_events); st=native.normalize_state(scorable,ev,w)
    out['merits_scope']=scope
    out['procedure_completion']=completion
    out['eligible_as_formal']=run_id in ('gpt_r1','gpt_r2','seed_r1','seed_r2')
    out['source_decisions']=state['flags'].get('verdict_dispositions') or rs['verdict']
    rubric=load(case/'rubric/rubric.json')
    criteria=rubric['criteria'];must(rubric['case_id']==out['case_id'] and summary['rubric_sha256']==native.digest(rubric),'rubric changed')
    policy=load(run/'scores/execution_policy.json')
    must(policy==native._execution_policy(rubric,w) and native.digest(policy)==summary['execution_policy_sha256'],'native score policy changed')
    saved=load(run/'scores/scripted_items.json'); rows={x['id']:x for x in saved}
    must(len(rows)==len(saved) and set(rows)=={x['id'] for x in criteria},'native scored-item inventory mismatch')
    ap={i['id']:native.applicable(i,ev,st) for i in criteria}
    must(sorted(k for k,v in ap.items() if not v)==sorted(summary['na_items']),'native NA result mismatch')
    scripts={}; active=[]
    for i in criteria:
        k=i['id']; orig=rows[k]
        must(orig['max_points']==i['max_points'] and ((orig['status']=='N/A')==(not ap[k])),'native item maximum or eligibility mismatch')
        if not ap[k]:continue
        if i['method']=='script':
            try:
                v=native.check(i,st,ev,w,mock=False)
            except (ValueError, KeyError, TypeError) as err:
                must(orig.get('status')=='pending','native script no longer reproducible')
                v=orig
            must(all(orig.get(field)==v.get(field) for field in ('id','status','score','evidence','max_points')),'script row mismatch: '+k)
            scripts[k]=orig
        else:active.append(i)
    must(summary['raw_denominator']==sum(i['max_points'] for i in criteria) and summary['applicable_denominator']==sum(i['max_points'] for i in criteria if ap[i['id']]),'denominator differs from native')
    payload=native.evidence_payload(w,run,st,ev,active,rubric); pack=native.pack_payload(payload)
    h=native.digest({'protocol':NATIVE,'payload':pack,'schema':native.quality_schema(rubric),'instructions':native.GRADER_INSTRUCTION,'config':{}})
    art=[a['path'] for a in payload['artifacts']]
    names=load(runtime/'config.json')['models']
    out.update({'source_event_head':events.entries[-1]['hash'],'freeze_fingerprint':fp,'rubric_sha256':native.digest(rubric),'quality_input_hash':h,'raw_maximum':summary['raw_denominator'],'eligible_maximum':summary['applicable_denominator'],'na_items':summary['na_items'],'outcome_item':'O01 included according to native rubric; no extra penalty or outcome reweight','run_type':'calibration' if run_id.startswith('calibration') else 'formal'})
    for name,provider in PROVIDERS.items():
        p=run/'scores'/('grader_'+name+'.json'); g={}; ident=None; issue=None
        try:
            must(p.is_file(),'native grader not yet available')
            q=load(p)
            g,ident=verified_model(run,provider,name,names['grader_'+name],active,q,h,pack,rubric,ev,art,native)
        except (ValueError,KeyError,TypeError,OSError) as ex:issue=str(ex)
        result=combine(criteria,ap,scripts,g)
        if issue: result.update(status='pending',points=None,percent=None,reason=issue)
        out['scores'][name]={**result,'model':names['grader_'+name],'response_identity':ident}
    return dict(out,status='completed' if all(r['status']=='completed' for r in out['scores'].values()) else 'pending')

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runtime',type=Path,required=True);p.add_argument('--case',required=True);p.add_argument('--run',required=True)
    a=p.parse_args(argv)
    try:
        must(a.case in LABELS,'unrecognized registered case')
        # Native updater holds exclusive flock. Require read-only shared lock when file exists.
        lock=a.runtime/LABELS[a.case]/'.run.lock'
        with contextlib.ExitStack() as stack:
            if lock.is_file():
                import fcntl
                f=stack.enter_context(lock.open('rb'));fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
            out=derive(a.runtime,a.case,a.run)
    except (OSError,ValueError,TypeError,KeyError,ImportError) as ex:
        out={'protocol':PROTOCOL,'case_id':'CA-PILOT-'+a.case,'run':a.run,'status':'pending','error':str(ex),'scores':{g:{'status':'pending','percent':None} for g in PROVIDERS}}
    print(json.dumps(out,ensure_ascii=False,indent=2))
    return 0 if out['status']=='completed' else 3
if __name__=='__main__':raise SystemExit(main())
