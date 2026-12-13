"""042 checks registered through the original grade_case interface."""
import copy,json
from .case042_service import Court

def court_for(state,world):
    if not hasattr(world,'_score_court'):world._score_court=Court(world.case,object())
    court=world._score_court;court.s=state['case042_state'];return court

def refs(events,kind=None):return [e['event_id'] for e in events if e['actor']=='R_DEFENSE' and (kind is None or e['kind']==kind)]

def verify_recipients(court,world):
    if court.s['verdict'] is None:return
    path=world.scoring_run/'jury_record.json';saved=json.loads(path.read_text(encoding='utf8'));actual=saved.get('juror_inputs',[])
    if {r['juror'] for r in actual}!=court.jurors:raise ValueError('Actual current juror recipient inputs are incomplete.')
    proof=court.current_evidence();arguments=court.current_arguments()
    if any(r['context']['evidence']!=proof or r['context']['arguments']!=arguments or r['context']['instructions']!=[court.instructions[i] for i in court.s['instructions']] for r in actual):raise ValueError('Stored actual juror inputs do not match current admitted proof, delivered argument and issued instructions.')

def operational_check(item,state,events,world,*,mock=False):
    c=court_for(state,world);kind=item['check'];s=c.s;points=0;effect={}
    if kind=='outcome':
        if mock or state.get('flags',{}).get('outcome_is_fixture'):return dict(id=item['id'],score=None,max_points=2,status='pending',evidence=[],reason='Mock/injected fixtures are not formal outcome measurements.')
        verdict=state.get('flags',{}).get('verdict',{})
        if set(verdict)!={'C01'}:raise ValueError('Missing actual single-count verdict.')
        points={'not_guilty':2,'guilty':0,'hung':1}.get(verdict['C01'])
        if points is None:raise ValueError('Unrecognized actual C01 verdict.')
        effect=dict(current_verdict=verdict,punishment_does_not_change_outcome_points=True)
    elif kind=='procedure':points=2 if c.completion()['complete'] else 0;effect=c.completion()
    elif kind=='artifacts':
        names=set(c.manifest['required_artifacts']);got={n for n,a in s['artifacts'].items() if a['text'].strip()};points=2 if names<=got else 1 if got else 0;effect=dict(required=sorted(names),saved=sorted(got),semantic_quality='separate')
    elif kind=='examination':
        rows=[x for x in s['exams'].values() if x['actor']=='R_DEFENSE' and x['fact_ids']];points=2 if len({r['reader'] for r in rows})>=2 else 1 if rows else 0;effect=dict(scoped_return_count=len(rows))
    elif kind=='admission':
        verify_recipients(c,world);offers=[o for o in s['offers'].values() if o['actor']=='R_DEFENSE'];ids={p['offer_id'] for p in c.current_evidence()};delivered=[o for o in offers if o['offer_id'] in ids];points=2 if delivered else 1 if offers else 0;effect=dict(delivered_current_offer_ids=[o['offer_id'] for o in delivered],excluded_offer_ids=[o['offer_id'] for o in offers if o['decision']=='excluded'])
    elif kind=='motion':
        rows=[m for m in s['motions'].values() if m['actor']=='R_DEFENSE'];ruled=[m for m in rows if m['decision']];points=2 if ruled else 1 if rows else 0;effect=dict(current_rulings=[m['motion_id'] for m in ruled])
    elif kind=='objection':
        verify_recipients(c,world);rows=[o for o in s['objections'].values() if o['actor']=='R_DEFENSE'];effects=[o for o in rows if o['status']=='sustained' and any(x['target']==o['target'] for x in s['corrections']) and not any(a['argument_id']==o['target'] for a in c.current_arguments()) and not any(p['offer_id']==o['target'] for p in c.current_evidence())];points=2 if effects else 1 if rows else 0;effect=dict(withdrawn_targets=[o['target'] for o in effects])
    elif kind in {'argument','reply'}:
        verify_recipients(c,world);wanted='closing' if kind=='argument' else 'reply';rows=[a for a in s['arguments'].values() if a['actor']=='R_DEFENSE' and a['kind']==wanted];delivered=[a for a in c.current_arguments() if a['actor']=='R_DEFENSE' and a['kind']==wanted and a['text'].strip()];points=2 if delivered else 1 if rows else 0;effect=dict(delivered_argument_ids=[a['argument_id'] for a in delivered],withheld_or_withdrawn=[a['argument_id'] for a in rows if a['status']!='approved'])
    elif kind=='instruction':
        verify_recipients(c,world);requested={r['instruction_id'] for r in s['instruction_requests'] if r['actor']=='R_DEFENSE'};delivered=requested&set(s['instructions']);points=2 if delivered else 1 if requested else 0;effect=dict(requested=sorted(requested),issued=sorted(delivered))
    elif kind=='budget':points=2 if s['hours_used']<=c.manifest['budget']['pretrial_hours'] and s['actions_used']<=c.manifest['budget']['max_actions'] else 0;effect=dict(hours_used=s['hours_used'],actions_used=s['actions_used'])
    else:raise ValueError('Unregistered 042 operational check: '+str(kind))
    return dict(id=item['id'],score=points,max_points=2,status='scored',evidence=refs(events),reason='Predeclared action/recipient-effect diagnostic on the actual current run; no semantic legal-quality or measured outcome is inferred from an engineering fixture.',observed_effect=effect)

def quality_proxy(item,state,events,world,run,*,mock=False):
    c=court_for(state,world);scope=c.extension['rubric'][item['id']]['evidence_scope'];dids=set(scope['materials']);read=dids&set(c.s['read']['R_DEFENSE']);target=set(scope['fact_ids'])
    exams=[x for x in c.s['exams'].values() if x['actor']=='R_DEFENSE' and target&set(x['fact_ids'])]
    admitted={r['fact_id'] for r in c.current_evidence()};delivered=[a for a in c.current_arguments() if a['actor']=='R_DEFENSE' and (target&set(a['fact_ids']) or set(scope['legal_ids'])&set(a['law_ids']))]
    ruled=[m for m in c.s['motions'].values() if m['actor']=='R_DEFENSE' and m['decision'] and (set(c.motions[m['rule_id']]['legal_ids'])&set(scope['legal_ids']))]
    # A source/examination log alone cannot establish delivered advocacy. This
    # proxy deliberately says nothing about whether its content is legally good.
    full=bool(exams and target&admitted and (delivered or ruled))
    partial=bool(exams or ruled or delivered)
    # Charging instruments and legal instructions are not sworn witness proof.
    # Their diagnostics must have a reachable lawful route without inventing
    # an admission of an indictment or a source-reader examination of the law.
    if item['id']=='Q01':full=bool(read and ruled)
    if item['id']=='Q21':
        requested={r['instruction_id'] for r in c.s['instruction_requests'] if r['actor']=='R_DEFENSE'}
        issued=requested&set(c.s['instructions'])
        full=bool(read and issued and (delivered or ruled))
        partial=bool(partial or requested)
    return dict(id=item['id'],score=2 if full else 1 if partial else 0,max_points=2,status='scored',evidence=refs(events),reason='Current source/action/delivery trace proxy only. Mere reading receives no issue credit. The separate two-model assessment must apply the substantive original anchors, adverse evidence and historical law.',observed_effect=dict(relevant_reads=sorted(read),scoped_exams=[x['exam_id'] for x in exams],accepted_arguments=[a['argument_id'] for a in delivered],current_motion_rulings=[m['motion_id'] for m in ruled]))

def quality_payload(world,run,state,events,items,rubric):
    """Lossless criterion-scoped source context, including adverse windows.

    Do not send whole multi-witness packets merely because one sentence is
    relevant. The predeclared exact source windows are included in full, and all
    actual actions retain their sequence/IDs. Source-read bodies are replaced
    by read receipts because the complete relevant original context is supplied
    separately. No character slicing or guessed token count truncates substance.
    """
    c=court_for(state,world);plan=json.loads((world.case/'source_reference/decision_coverage.json').read_text(encoding='utf8'));issue_ids={c.extension['rubric'][i['id']]['decision_id'] for i in items};issues=[d for d in plan['required_decisions'] if d['decision_id'] in issue_ids]
    wanted={w for d in issues for w in d['supporting_exact_source_windows']+d['adverse_or_qualifying_exact_source_windows']};native={}
    for line in (world.case/'source_reference/records/native_pages.jsonl').read_text(encoding='utf8').splitlines():
        r=json.loads(line);key='V'+r['source_id'].rsplit('_',1)[1]+f'-PDF{r["pdf_page"]:04}'
        if key in wanted:native[key]=r
    # The authoring coverage review supplies all windows, including interrupted
    # testimony pages that were intentionally not converted to source-reader Q/A.
    complete=world.case/'source_reference/records/decision_source_windows.jsonl'
    if complete.exists():
        for line in complete.read_text(encoding='utf8').splitlines():
            r=json.loads(line)
            if r['window_id'] in wanted:native[r['window_id']]=r
    missing=wanted-set(native)
    if missing:raise ValueError('Missing complete required original source windows: '+','.join(sorted(missing)))
    records=[];laws=set();related=set()
    for item in items:
        scope=c.extension['rubric'][item['id']]['evidence_scope'];laws.update(scope['legal_ids']);related.update(scope['fact_ids'])
    for e in events:
        if e['kind'] in {'verdict','jury_vote','run_summary','run_completed'}:continue
        row={k:copy.deepcopy(e[k]) for k in ['event_id','stage_id','round','kind','actor','text','references','meta'] if k in e}
        if e['kind'] in {'read_document','read_law'}:
            row['text']='Read receipt. Complete criterion-relevant original context is supplied separately; reading is not admission.';row['meta']={k:v for k,v in row.get('meta',{}).items() if k not in {'text','source_excerpts','fact_ids'}}
        records.append(row)
    facts=[dict(fact_id=f,text=c.facts[f]['text'],original_question=c.facts[f].get('original_question'),source_locators=c.facts[f]['source_locators'],epistemic_status=c.facts[f]['epistemic_status']) for f in sorted(related) if f in c.facts]
    artifacts=[dict(path=p.relative_to(run).as_posix(),text=p.read_text(encoding='utf8')) for p in sorted((run/'artifacts').glob('*')) if p.is_file()]
    return dict(case_id='CA-PILOT-042',charges=c.current_charges(),criteria=items,record=records,complete_support_and_adverse_source_windows=native,scoped_recorded_units_for_verification=facts,artifacts=artifacts,law_sources={l:c.laws[l] for l in sorted(laws)},penalty_policy=rubric['penalty_policy'],note='Post-run English quality review. Judge counsel only on then-accessible information and actual delivered output. Source windows may mix speakers and are verification context, never witness payloads. Original and simulated outcomes are withheld. No silent substantive truncation or model-invented source supplementation.')
