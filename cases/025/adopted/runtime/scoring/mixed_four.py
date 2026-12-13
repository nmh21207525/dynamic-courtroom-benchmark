"""Apply partitioned-rubric-merged-v1 to the fixed-four-round source-scoped cases.

Every item has exactly one owner. The two grades share all script rows and the
same opportunities. No percentage penalty, outcome imputation or averaging of
component percentages is permitted.
"""
from __future__ import annotations
import csv
import hashlib
import json
from pathlib import Path
from .checks import applicable, check, normalize_events, normalize_state
from .grade import canonical, digest, load, save

PROTOCOL = 'partitioned-rubric-merged-v1'
EXECUTION = 'fixed-four-round-v1'
COUNTS = {'CA-PILOT-025': (9,22), 'CA-PILOT-026': (12,24)}
JUDGES = ('gpt', 'seed')


def partition(rubric):
    case_id = rubric['case_id']
    nm, nr = COUNTS[case_id]
    expected = {'script': {f'M{i:02}' for i in range(1,nm+1)} | {'O01'},
                'dual_model': {f'R{i:02}' for i in range(1,nr+1)}}
    items = rubric['criteria']
    ids = [i['id'] for i in items]
    if len(set(ids)) != len(ids) or set(ids) != expected['script'] | expected['dual_model']:
        raise ValueError('Incomplete or duplicated fixed rubric registration')
    for i in items:
        if i['id'] not in expected.get(i.get('method'), {}) or type(i['max_points']) is not int or i['max_points'] != 2:
            raise ValueError('Rubric ownership/maximum differs from registered protocol: ' + i['id'])
    m = {'protocol': PROTOCOL, 'execution_protocol': EXECUTION, 'case_id': case_id,
         'rubric_sha256': digest(rubric),
         'script_ids': [i['id'] for i in items if i['method']=='script'],
         'model_ids': [i['id'] for i in items if i['method']=='dual_model']}
    m['mapping_sha256'] = digest(m)
    return m


def blank(item, status, reason):
    return {'id':item['id'], 'score':None, 'max_points':item['max_points'], 'status':status, 'reason':reason, 'evidence':[]}


def eligible_outcome(item, world, state, events, eligible):
    if not eligible:
        return blank(item, 'pending', 'O01 requires a verified live reference/weak control for calibration or a formally authorized live candidate trial. Fixtures do not earn outcome points.')
    precise = state.get('case_extension', {}).get('court_state', {}).get('verdict') or {}
    flags = state.get('flags', {})
    if precise != flags.get('verdict_dispositions'):
        return blank(item, 'pending', 'Typed final dispositions are absent or do not match across the final records.')
    ids = {c['charge_id'] for c in world.manifest['charges']}
    if not ids or set(precise) != ids:
        return blank(item, 'pending', 'No complete, count-specific final dispositions.')
    # Original common outcome rule: all substantive acquittals=2, all guilty=0,
    # any other mix of REGISTERED merits/no-unanimous outcomes=1. Do not promote
    # set-aside or limitations orders to merits acquittals as in a legacy summary.
    known = {'guilty':'guilty','not_guilty':'not_guilty','court_acquittal':'not_guilty',
             'hung':'hung','no_unanimous_verdict':'hung'}
    if any(v not in known for v in precise.values()):
        return blank(item, 'pending', 'The common outcome scale has no registered merits score for every disposition: '+canonical(precise))
    values = {known[v] for v in precise.values()}
    refs = [e['event_id'] for e in events if e['kind']=='verdict' and e.get('round')==4]
    if len(refs)!=1:
        return blank(item, 'pending', 'The unique final round-four disposition event is missing.')
    return {'id':'O01','status':'scored','score':2 if values=={'not_guilty'} else 0 if values=={'guilty'} else 1,
            'max_points':2,'reason':'Registered common outcome rule applied once to the actual final count dispositions: '+canonical(precise),'evidence':refs}


# Only the 025 adapter can return these non-merits dispositions; neither
# receives an invented O01 grade. Checking this evidence is separate from
# assessing the merits of the judge's decision.
_MERITS = {'guilty','not_guilty','court_acquittal','hung','no_unanimous_verdict'}
_PROCEDURAL = {('C01','preliminary_set_aside'):('section_995','set_aside'),
               ('C02','dismissed_on_limitations'):('limitations','dismiss')}


def _known_unmapped(case_id, dispositions, charge_ids):
    if case_id!='CA-PILOT-025' or not isinstance(dispositions,dict) or set(dispositions)!=set(charge_ids):
        return False
    if any(not isinstance(k,str) or not isinstance(v,str) for k,v in dispositions.items()):
        return False
    nonmerits={(k,v) for k,v in dispositions.items() if v not in _MERITS}
    return bool(nonmerits) and nonmerits<=set(_PROCEDURAL)


def procedural_outcome_evidence(world, raw_state, events):
    """Proof for an observed 025 control outcome the O01 scale cannot score.
    Callers additionally require native four-round completion and a verified journal.
    """
    c=raw_state.get('case_extension',{}).get('court_state',{})
    ds=c.get('verdict'); ids=[i['charge_id'] for i in world.manifest['charges']]
    if not _known_unmapped(world.manifest['case_id'], ds, ids) or ds!=raw_state.get('flags',{}).get('verdict_dispositions'):
        return None
    verdicts=[e for e in events if e.get('kind')=='verdict']
    if len(verdicts)!=1: return None
    e=verdicts[0]
    if (e.get('round')!=4 or e.get('stage_id')!='r4_verdict' or e.get('actor')!='R_JUDGE'
        or not e.get('event_id') or e.get('meta',{}).get('result')!=ds):
        return None
    orders={}
    for charge,disp in ds.items():
        if disp in _MERITS: continue
        target,decision=_PROCEDURAL[charge,disp]
        if (c.get('dispositions') or {}).get(charge)!=disp:return None
        motions={key for key,m in c.get('motions',{}).items() if m.get('motion_id')==key
                 and m.get('charge_id')==charge and m.get('target')==target and m.get('decision')==decision}
        for action in events:
            if action.get('kind')!='rule_motion' or action.get('actor')!='R_JUDGE':continue
            receipt=action.get('meta',{}).get('result') or {}
            if (receipt.get('motion_id') in motions and receipt.get('target')==target
                and receipt.get('charge_id')==charge and receipt.get('decision')==decision and action.get('event_id')):
                orders[charge]=action['event_id']
                break
        if charge not in orders:return None
    return {'reason_code':'registered_nonmerits_without_O01_mapping','verdict_event_id':e['event_id'],
            'dispositions':dict(ds),'orders':orders}


def unmapped_control_outcome_only(score, typed_verdicts, charge_ids):
    """True only if both authenticated control reviews lack exactly the intentionally unmapped O01.
    A gate caller must independently rebuild the item rows and observed judicial evidence.
    Neither numerator, denominator, nor overall percent is substituted here.
    """
    o=score.get('outcome_observation')
    if (not _known_unmapped(score.get('case_id'),typed_verdicts,charge_ids)
        or score.get('mock') is not False or score.get('score_scope')!='calibration'
        or score.get('is_formal_result') is not False or score.get('quality_status')!='completed'
        or not isinstance(o,dict) or o.get('reason_code')!='registered_nonmerits_without_O01_mapping'
        or o.get('dispositions')!=typed_verdicts or not isinstance(o.get('verdict_event_id'),str) or not o['verdict_event_id']
        or not isinstance(o.get('orders'),dict) or set(o['orders'])!={k for k,v in typed_verdicts.items() if v not in _MERITS}
        or not all(isinstance(x,str) and x for x in o['orders'].values())):
        return False
    mapping=score.get('mapping') or {}
    if set(score.get('scores') or {})!=set(JUDGES):return False
    expected=set(mapping.get('script_ids',[]))|set(mapping.get('model_ids',[]))
    if 'O01' not in expected:return False
    maximum=None
    for name in JUDGES:
        row=score['scores'][name]
        if (row.get('status')!='pending' or row.get('points') is not None or row.get('percent') is not None
                or row.get('pending_items')!=['O01'] or row.get('validation_issues') or row.get('model_status')!='completed'
                or type(row.get('model_points')) is not int or type(row.get('maximum')) is not int or row['maximum']<=0):
            return False
        if maximum is not None and row['maximum']!=maximum:return False
        maximum=row['maximum']
        items=row.get('items') or []
        if len(items)!=len(expected) or {v['id'] for v in items}!=expected:return False
        for v in items:
            if v['id']=='O01':
                if v.get('status')!='pending' or v.get('score') is not None or v.get('owner')!='script':return False
            elif v.get('status')=='N/A':
                if v.get('score') is not None:return False
            elif (v.get('status')!='scored' or type(v.get('score')) is not int or v.get('score') not in (0,1,2)):return False
    return True

def combine(rubric, mapping, opportunities, scripts, model, *, allow_total):
    # Both scores use the exact same script rows and the precomputed opportunities.
    if mapping != partition(rubric):
        raise ValueError('Mixed scoring mapping changed')
    all_ids = {i['id'] for i in rubric['criteria']}
    if set(opportunities)!=all_ids or any(type(v) is not bool for v in opportunities.values()):
        raise ValueError('Invalid program-computed applicability')
    if set(scripts)!=set(mapping['script_ids']):
        raise ValueError('Incomplete or extraneous local script rows')
    expected_models = {i for i in mapping['model_ids'] if opportunities[i]}
    ret = {}
    for grader in JUDGES:
        source = model.get(grader) or {}
        model_rows = source.get('items') or []
        got = {r['id']:r for r in model_rows if isinstance(r,dict) and isinstance(r.get('id'),str)}
        good_reply = (not expected_models or (source.get('status')=='completed' and set(got)==expected_models
                        and len(got)==len(model_rows) and not source.get('validation_issues')))
        rows=[]
        for item in rubric['criteria']:
            k=item['id']; is_script=k in scripts
            if not opportunities[k]:
                v=blank(item,'N/A',item.get('na_condition') or 'Inapplicable by the registered program rule.')
            else:
                r=(scripts if is_script else got).get(k,{})
                if r is None or r.get('id') != k or r.get('status')!='scored' or type(r.get('score')) is not int or r['score'] not in (0,1,2):
                    v=blank(item,'pending',(r or {}).get('reason') or 'No validated assigned item yet.')
                else:
                    v={'id':k,'score':r['score'],'max_points':2,'status':'scored','reason':r.get('reason',''),'evidence':list(r.get('evidence',[]))}
            v.update(owner='script' if is_script else grader, title=item['label']); rows.append(v)
        pending=[r['id'] for r in rows if r['status']=='pending']
        maximum=sum(r['max_points'] for r in rows if r['status']!='N/A')
        points=sum(r['score'] for r in rows if r['status']=='scored')
        complete=bool(allow_total and not pending and good_reply and maximum)
        def subtotal(owner):
            subset=[r for r in rows if r['owner']==owner and r['status']!='N/A']
            return sum(r['score'] for r in subset) if all(r['status']=='scored' for r in subset) else None
        ret[grader]={'status':'completed' if complete else 'pending','points':points if complete else None,
                     'maximum':maximum,'percent':round(100*points/maximum,6) if complete else None,
                     'script_points':subtotal('script'),'model_points':subtotal(grader) if good_reply else None,
                     'earned_valid_points':points,'pending_items':pending,'items':rows,
                     'model_status':source.get('status','not_started'), 'validation_issues':source.get('validation_issues',[])}
    return ret


def _real_role(run, provider, requested, accepts_role, *, transport=None, observed=None):
    # ResponsesBackend commits the exact accepted reply before advancing court
    # state. Unlike Ark/HTTP, the standard Codex CLI does not attest an observed
    # model name. Its own authenticated native-turn record carries separate
    # evidence; do not treat not_reported as a provider-verified model name.
    for p in (run/'call_cache').glob('*.json'):
        saved=load(p,{}); r=saved.get('record',{})
        if not (r.get('ok') is True and accepts_role(r.get('role')) and r.get('provider')==provider
                and (transport is None or r.get('transport')==transport)
                and r.get('model')==requested and saved.get('request_hash')==r.get('request_hash')==p.stem):
            continue
        if observed is not None:
            # A live-environment response must have actually been used on this control trajectory.
            try: reply=json.loads(saved.get('response',{}).get('text',''))
            except (ValueError,TypeError):continue
            if (r['role'],digest(reply)) not in observed:continue
        identity=saved.get('response',{}).get('model_identity',{})
        if identity.get('requested_model')!=requested or identity.get('match')!=r.get('model_identity_match'):
            continue
        match=identity['match']; reported=identity.get('reported_model')
        if reported!=r.get('reported_model'):continue
        if match=='exact' and reported==requested:return True
        if (provider=='ark' and match=='known_provider_alias' and identity.get('policy')=='ark-seed-response-alias-1'
                 and requested=='doubao-seed-evolving' and reported=='doubao-seed-evolving-latest-version'):return True
        if provider=='packy' and r.get('transport')=='codex_cli' and match=='not_reported' and not reported:
            e=saved['response'].get('transport_evidence',{})
            if (e.get('requested_model')==requested and e.get('completed_turns')==1
                    and e.get('event_stream_complete') is True and e.get('usage_complete') is True
                    and e.get('fresh_ephemeral_session') is True):return True
    return False


def _real_defense(run, provider, transport=None):
    cfg=load(Path(__file__).resolve().parents[1]/'config.json')
    return _real_role(run,provider,cfg['models']['gpt' if provider=='packy' else 'seed'],lambda role:role=='R_DEFENSE',transport=transport)


def _real_environment(run, transport, raw):
    cfg=load(Path(__file__).resolve().parents[1]/'config.json')
    used={(r.get('role'),digest(r['accepted_response'])) for r in raw.get('case_extension',{}).get('model_requests',[])
          if isinstance(r,dict) and 'accepted_response' in r and isinstance(r.get('role'),str)}
    return _real_role(run,'packy',cfg['models']['environment'],lambda role:isinstance(role,str) and role.startswith('R_') and role!='R_DEFENSE',
                      transport=transport,observed=used)


def write_csv(path, rows, fields):
    path.parent.mkdir(exist_ok=True,parents=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as fp:
        w=csv.DictWriter(fp,fieldnames=fields,extrasaction='ignore'); w.writeheader()
        for row in rows:
            w.writerow({k:(canonical(v) if isinstance(v,(list,dict)) else v) for k,v in row.items()})
    tmp.replace(path)


def grade_fixed(case, run, graders=('packy','ark'), mock=False, config=None):
    from engine.world import World
    from engine.journal import Journal
    from run_case import content_fingerprint, frozen
    from .four_model import evaluate
    case=Path(case).resolve();run=Path(run).resolve()
    if run.parent!=case/'runs':
        raise ValueError('Run is outside the selected case')
    world=World(case/'world'); rubric=load(case/'rubric/rubric.json'); mapping=partition(rubric)
    rc=load(run/'run_config.json'); trial=load(run/'summary.json'); raw=load(run/'state.json'); journal=Journal(run/'author_events.jsonl')
    if rc is None or trial is None or raw is None or not journal.entries or not journal.verify():
        raise ValueError('Missing or unverified native execution inputs')
    if world.manifest['case_id']!=mapping['case_id'] or trial.get('case_id')!=mapping['case_id'] or rc.get('case')!=case.name or trial.get('run')!=run.name:
        raise ValueError('Foreign case/run input')
    if not all(o.get('execution_protocol')==EXECUTION for o in (rc,raw,trial)) or world.execution_protocol!=EXECUTION:
        raise ValueError('The run does not use fixed-four-round-v1; preserve its own results.')
    transport=rc['transport']; fp,_=content_fingerprint(case,transport)
    if fp!=rc.get('content_fingerprint') or fp!=trial.get('content_fingerprint'):
        raise ValueError('Runtime, evidence package, rubric or transport changed; refused to score another snapshot.')
    if type(rc.get('mock')) is not bool or type(trial.get('mock')) is not bool or (mock and not rc['mock']):
        raise ValueError('Refusing to score a live run as offline or use a run missing its recorded mode.')
    if any(rc.get(k)!=trial.get(k) for k in ('candidate','profile','mock','transport')):
        raise ValueError('Conflicting run modes')
    completed=world.execution_completion(raw,journal.entries)
    if trial.get('status')!='completed' or not completed['complete'] or completed.get('visited_rounds')!=[1,2,3,4]:
        raise ValueError('A completed and verified four-round trial is required; no result was changed.')
    mock=bool(mock or rc.get('mock') or trial.get('mock') or raw.get('flags',{}).get('injected_backend_fixture') or trial.get('flags',{}).get('injected_backend_fixture'))
    profile=rc.get('profile'); candidate=rc.get('candidate')
    baseline=(profile in ('reference','weak') and candidate is None and
              run.name=='calibration_'+str(profile)+('_mock' if rc.get('mock') else ''))
    if profile is not None and not baseline:
        raise ValueError('Only the registered, named reference and weak control runs may receive pre-freeze calibration scores.')
    live_baseline=baseline and not mock
    formal=False
    if live_baseline and not _real_environment(run,transport,raw):
        raise ValueError('Missing authenticated native environment reply used by this calibration control; no calibration score.')
    if not mock and not baseline:
        frozen(case,transport,False,fp)  # Explicit score/run entry points must enforce the same gate.
        formal=candidate in {'ark','packy'} and _real_defense(run,candidate,transport if candidate=='packy' else 'http')
        if not formal:
            raise ValueError('Missing authenticated native defense reply; no formal score.')
    measurable=(live_baseline or formal)
    events=normalize_events(journal.entries); state=normalize_state(raw,events,world)
    opp={i['id']:applicable(i,events,state) for i in rubric['criteria']}
    if opp['O01'] is not True:
        raise ValueError('Reserved O01 cannot silently be excluded')
    if any(type(v) is not bool for v in opp.values()): raise ValueError('Invalid applicability result')
    script={}; quality=[]
    for item in rubric['criteria']:
        k=item['id']
        if item['method']=='dual_model':
            if opp[k]: quality.append(item)
        elif not opp[k]: script[k]=blank(item,'N/A',item['na_condition'])
        elif k=='O01': script[k]=eligible_outcome(item,world,state,events,measurable)
        else:
            try:
                row=check(item,state,events,world,mock=mock)
                if row.get('id')!=k or row.get('status')!='scored' or type(row.get('score')) is not int or row['score'] not in (0,1,2):
                    raise ValueError('Invalid script rating')
                script[k]=row
            except (ValueError,TypeError,KeyError) as e:
                script[k]=blank(item,'pending','Unable to verify registered script item: '+str(e))
    # Calls are bound to immutable trace + rubric; including all state risks
    # binding to private data by value in public reports, so expose hashes only.
    context={'protocol':PROTOCOL,'execution_protocol':EXECUTION,'case_id':mapping['case_id'],'run_id':run.name,
             'mapping_sha256':mapping['mapping_sha256'],'config':config or {},
             'execution_fingerprint':digest({'rc':rc,'immutable_content':fp,'journal_head':journal.entries[-1]['hash'],'state':digest(raw)})}
    model=evaluate(world,run,rubric,state,events,quality,graders,mock,context)
    scores=combine(rubric,mapping,opp,script,model,allow_total=measurable)
    diag=[r for k,r in script.items() if k!='O01' and r['status']!='N/A']
    diag_pct=round(100*sum(r['score'] for r in diag)/(2*len(diag)),6) if diag and all(r['status']=='scored' for r in diag) else None
    model_done=all(model.get(g,{}).get('status')=='completed' for g in JUDGES)
    total_done=all(s['status']=='completed' for s in scores.values())
    result={'protocol':PROTOCOL,'case_id':mapping['case_id'],'run':run.name,'profile':profile,'candidate':candidate,
            'status':'offline' if mock else ('completed' if total_done else 'pending'),
            'mock':mock,'execution_protocol':EXECUTION,'execution_completion':completed,'fingerprint':fp,
            'mapping':mapping,'scores':scores,'quality_status':'offline_not_called' if mock else 'completed' if model_done else 'pending',
            'applicable_denominator':scores['gpt']['maximum'],'raw_denominator':2*len(rubric['criteria']),
            'na_items':[k for k,v in opp.items() if not v],'scripted_status':'completed' if all(r['status']!='pending' for r in script.values()) else 'pending',
            'calibration_diagnostic_pct':diag_pct,'scripted_pct':None,
            'is_formal_result':formal and total_done,'is_calibration_result':live_baseline and total_done,
            'score_scope':'offline' if mock else 'calibration' if live_baseline else 'formal',
            'protocol_note':'Identical mixed scoring for verified live controls and candidate trials. Controls contribute only to pre-freeze calibration, never candidate averages. The M-item percentage is descriptive only. No model can infer applicability or impose an extra penalty.'}
    if live_baseline:
        result['outcome_observation']=procedural_outcome_evidence(world,raw,events)
    out=run/'scores';out.mkdir(exist_ok=True)
    save(out/'execution_policy.json',mapping);save(out/'scripted_items.json',list(script.values()))
    rows=[dict(r,combined_grader=g) for g,s in scores.items() for r in s['items']]
    write_csv(out/'items.csv',rows,['combined_grader','id','title','owner','status','score','max_points','evidence','reason'])
    save(out/'summary.json',result); summarize_fixed(case)
    return result


def summarize_fixed(case):
    case=Path(case)
    from engine.registry import expected_protocol
    if expected_protocol(case)!=EXECUTION:raise ValueError('Expected a fixed four-round case')
    rows=[]; groups={}
    for p in sorted((case/'runs').glob('*/scores/summary.json')):
        r=load(p)
        if r.get('protocol')!=PROTOCOL or r.get('execution_protocol')!=EXECUTION or r.get('case_id') not in COUNTS or r.get('score_scope') not in ('formal','calibration','offline'):continue
        line={'case_id':r['case_id'],'run':r['run'],'profile':r.get('profile'),'candidate':r.get('candidate'),'status':r['status'],
              'mock':r['mock'],'rounds':r['execution_completion']['visited_rounds'],'maximum':r['applicable_denominator'],
              'calibration_diagnostic_pct':r.get('calibration_diagnostic_pct')}
        for g in JUDGES:
            s=r['scores'][g]
            for field in ('status','points','percent'):line[f'{g}_combined_{field}']=s[field]
            if r['score_scope']=='formal' and not r['mock'] and not r.get('profile') and r.get('candidate') and s['status']=='completed':
                groups.setdefault((r['candidate'],g,r['fingerprint']),[]).append(s['percent'])
        rows.append(line)
    fields=['case_id','run','profile','candidate','status','mock','rounds','maximum','calibration_diagnostic_pct']+[f'{g}_combined_{f}' for g in JUDGES for f in ('status','points','percent')]
    out=case/'scores';write_csv(out/'summary.csv',rows,fields)
    result={'protocol':PROTOCOL,'execution_protocol':EXECUTION,'runs':rows,'candidate_means':[
        {'candidate':candidate,'grader':g,'fingerprint':fp,'n_completed':len(v),'mean_percent':round(sum(v)/len(v),6)}
        for (candidate,g,fp),v in sorted(groups.items())]}
    save(out/'summary.json',result)
    return result
