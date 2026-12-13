"""Selective model-quality correction. One original receipt, at most two more logical requests;
each has the entire grading record and only unresolved work can affect the accepted row set."""
from pathlib import Path
import hashlib
import json

PROTOCOL = 'quality-item-correction-v2'
MAX_CORRECTIONS=2

def need(ok,why):
    if not ok:raise ValueError("quality correction: "+why)

def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()

def plan(number, provider, h, pending, issues, base, packed):
    need(0<number<=MAX_CORRECTIONS,'unregistered correction attempt')
    target=list(pending)
    # Preserve all evidence, all anchors, original actors, order, and content. Only
    # requested judge output is restricted, not the actual court record.
    bad=[{'id':x['id'],'reason':x['reason']} for x in issues]
    return {'context':f'quality-item-repair-v2-{provider}-{h[:16]}-{number}',
       'schema_name':'legal_quality_score_repair','ids':target,
       'instructions':base+' Correction request. Return exactly the IDs in requested_ids, once each. Do not regrade accepted items. Use only bare event IDs or exact artifact paths from the unchanged full record. Supply severe-error corrections only if requested; otherwise use an empty severe_errors list. Do not substitute a verdict for evidence.',
       'input':{'repair_protocol':PROTOCOL,'attempt':number,'original_grading_input_sha256':h,
                'requested_ids':target,'prior_validation_issues':bad,
                'check_severe_errors':any('severe-error' in x['reason'].lower() for x in issues),
                'full_record':packed}}

def initial_rejection(scope,provider,model,pack,rubric,api):
    """A transport-rejected response never supplies a grade. Accept only a real
    structured-schema/JSON rejection paired with its original attempt ledger.
    Finance, rate, provenance, missing usage, and size errors are not promoted."""
    slot='score-'+provider+'/1';run=Path(scope)
    journal=run/'model_io.jsonl'; attempts=run/'call_attempts.jsonl'
    if not journal.exists() or not attempts.exists():return None
    allowed={'schema_mismatch','invalid_json'}; candidates={}
    # Fast negative lookup: a trial's attempt metadata is much smaller than its
    # full request/output journal. Always do this on resume before a new original call.
    failures=set()
    with attempts.open(encoding='utf8') as f:
        for line in f:
            if slot not in line:continue
            e=json.loads(line)
            if e.get('slot')!=slot or e.get('provider')!=provider or e.get('model')!=model:continue
            if e.get('ok') is True:return None
            if e.get('ok') is False and e.get('error_code') in allowed:
                failures.add((e.get('request_hash'),e['error_code']))
    if not failures:return None
    with journal.open(encoding='utf8') as f:
        for line in f:
            if slot not in line:continue
            e=json.loads(line)
            if e.get('slot')!=slot:continue
            b=e.get('request',{});fmt=b.get('text',{}).get('format',{})
            if b.get('model')!=model or b.get('instructions')!=api.GRADER_INSTRUCTION or b.get('input')!=api.canonical(pack) or fmt.get('name')!='legal_quality_score' or fmt.get('schema')!=api.quality_schema(rubric):continue
            if 'response' in e:return None  # immutable successful source, including an imperfect grade
            h=e.get('request_hash')
            if (isinstance(h,str) and len(h)==64 and e.get('error') in allowed and 'rejected_response' in e):
                candidates[h]={'request_hash':h,'error':e['error'],'rejected_payload_sha256':digest(e['rejected_response'])}
    matched={k:v for k,v in candidates.items() if (k,v['error']) in failures}
    if not matched:return None
    need(len(matched)==1,'ambiguous initial rejected request')
    return {'mode':'transport-rejected-no-items-accepted','slot':slot,**next(iter(matched.values()))}

def initial_assessment(assess,base,items,ev,art,rubric):
    if isinstance(base,dict) and set(base)=={'rejected_initial_envelope'}:
        # This is an adapter state, never represented as an answer supplied by a model.
        q=assess({'items':[],'severe_errors':[]},items,ev,art,rubric)
        q['validation_issues'].append({'id':None,'reason':'Original response failed JSON/schema validation; check severe-error diagnostics along with all unscored rows.'})
        return q
    return assess(base,items,ev,art,rubric)

def apply(assess, base, repairs, items, ev, art, rubric, provider,h, instr,pack, receipt=None):
    q=initial_assessment(assess,base,items,ev,art,rubric)
    accepted={x['id']:x for x in q['items'] if x['status']=='scored'}
    severe={(x['category'],x['event_id']):x for x in q['severe_errors']}
    issues=list(q['validation_issues'])
    ordered=[x['id'] for x in items]; by={x['id']:x for x in items}
    for n,a in enumerate(repairs,1):
        pending=[x for x in ordered if x not in accepted]
        need(bool(issues or pending),'attempt after completion')
        spec=plan(n,provider,h,pending,issues,instr,pack)
        need(a['plan_sha256']==digest(spec) and a['ordinal']==n and a['ids']==pending,'attempt binding differs')
        if a['status'] in ('reserved','request_failed','interrupted'):
            continue  # no answer contributed
        need(a['status']=='returned' and isinstance(a.get('reply'),dict),'invalid outcome')
        if receipt:receipt(spec,a['reply'])
        part=assess(a['reply'],[by[x] for x in pending],ev,art,rubric)
        # New items never override accepted items. An unrequested correction must
        # pass the normal inventory check and is never accepted as a replacement.
        accepted.update({x['id']:x for x in part['items'] if x['status']=='scored'})
        if spec['input']['check_severe_errors']:
            for x in part['severe_errors']:severe.setdefault((x['category'],x['event_id']),x)
        issues=list(part['validation_issues'])
        if not spec['input']['check_severe_errors'] and a['reply'].get('severe_errors'):
            issues.append({'id':None,'reason':'Unrequested severe-error output; return no extra diagnostic.'})
    pending=[x for x in ordered if x not in accepted]
    miss={x['id']:x['reason'] for x in issues if x['id'] is not None}
    rows=[accepted[k] if k in accepted else {'id':k,'status':'pending','score':None,'max_points':by[k]['max_points'],
         'evidence':[],'reason':miss.get(k,'No valid model item.')} for k in ordered]
    return {'items':rows,'severe_errors':list(severe.values()),'validation_issues':issues,
            'status':'pending' if pending or issues else 'completed'},pending

def complete(*,api,run,name,h,provider,backend,ledger,base,items,ev,art,rubric,pack,stop_type):
    file=Path(run)/'scores'/f'corrections_{name}_v2.json'
    stamp={'protocol':PROTOCOL,'base_sha256':digest(base),'input_sha256':h,
           'provider':provider,'model':backend.model,'max_corrections':MAX_CORRECTIONS}
    record=api.load(file,{**stamp,'attempts':[]})
    need(all(record.get(k)==v for k,v in stamp.items()),'different original response/input or provider')
    rows=record['attempts']; need(isinstance(rows,list) and len(rows)<=MAX_CORRECTIONS,'over budget')
    # If interrupted after reservation, count the slot; if its original response
    # was durably logged before interruption, read exactly that response offline.
    for n,a in enumerate(rows,1):
        if a.get('status')=='reserved':
            prev,pending=apply(api._assess_reply,base,rows[:n-1],items,ev,art,rubric,provider,h,api.GRADER_INSTRUCTION,pack)
            spec=plan(n,provider,h,pending,prev['validation_issues'],api.GRADER_INSTRUCTION,pack)
            need(a['plan_sha256']==digest(spec),'interrupted request changed')
            name_slot=spec['context']+'/1'
            p=Path(run)/'model_io.jsonl'
            replies=[]
            if p.is_file():
                with p.open(encoding='utf8') as f:
                    for line in f:
                        if name_slot not in line:continue
                        obj=json.loads(line); b=obj.get('request',{})
                        if (obj.get('slot')==name_slot and obj.get('provider')==provider and b.get('model')==backend.model and
                            b.get('input')==api.canonical(spec['input']) and b.get('instructions')==spec['instructions'] and 'response' in obj):
                            replies.append(json.loads(obj['response']['text']))
            if len({digest(x) for x in replies})==1:a.update(status='returned',reply=replies[-1])
            else:a.update(status='interrupted')
            api.save(file,record)
    while True:
        assessed,pending=apply(api._assess_reply,base,rows,items,ev,art,rubric,provider,h,api.GRADER_INSTRUCTION,pack)
        if assessed['status']=='completed' or len(rows)>=MAX_CORRECTIONS:break
        n=len(rows)+1;s=plan(n,provider,h,pending,assessed['validation_issues'],api.GRADER_INSTRUCTION,pack)
        a={'ordinal':n,'plan_sha256':digest(s),'ids':pending,'status':'reserved'};rows.append(a);api.save(file,record)
        ledger.set_context(s['context'])
        print(f"[quality correction] {name}: {n}/{MAX_CORRECTIONS}; outstanding items={pending}; complete evidence retained",flush=True)
        try:
            reply=backend.json_call(s['instructions'],api.canonical(s['input']),api.quality_schema(rubric),s['schema_name'],role='SCORER_REPAIR',tag=Path(run).name)
            a.update(status='returned',reply=reply)
        except stop_type:
            raise
        except Exception as e:
            a.update(status='request_failed',error_type=type(e).__name__);api.save(file,record)
            # On an outage don't immediately spend the remaining application attempt.
            break
        api.save(file,record)
    assessed,_=apply(api._assess_reply,base,rows,items,ev,art,rubric,provider,h,api.GRADER_INSTRUCTION,pack)
    return assessed,record if rows else None
