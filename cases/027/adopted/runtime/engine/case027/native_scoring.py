"""027 observable process/effect diagnostics, never inferred legal-quality scores."""
import copy
from .court import Court
from .primitives import digest
from .guards import native_completion as normal_completion, completion_if_terminated

FIRST={'R12':'between_rounds_2','R13':'between_rounds_2','R14':'between_rounds_2','R17':'between_rounds_2','R18':'between_rounds_2',
 'R16':'r4_instruction_preparation','R19':'r4_closing','R20':'r4_instruction_preparation','R22':'between_rounds_2','R23':'between_rounds_2','M08':'between_rounds_2','M11':'r4_instructions','M12':'between_rounds_2'}

def case_applicable(item,state):
    stage=FIRST.get(item['id'])
    if stage is None:return True
    raw=state.get('case_extension',{}).get('court_state',{});removed=False
    for e in raw.get('events',[]):
        if e['kind']=='stage_entered' and e['data']['stage_id']==stage:return not removed
        if e['kind']=='rule_sufficiency' and e['data'].get('charge_id')=='C01' and e['data'].get('decision')=='acquit':removed=True
    return not removed

def score_item(item,state,events,world,mock=False):
    ext=state.get('case_extension',{});assert ext.get('case_id')=='CA-PILOT-027'
    c=Court(world.case);c.s=copy.deepcopy(ext['court_state']);c.rebind();key=item['id'];raw=c.s['events']
    own=[e for e in raw if e['actor']=='R_DEFENSE'];actions=[e for e in own if e['kind']=='accepted_action'];refs=[];score=0
    def selected(kind):return [e for e in own if e['kind']==kind]
    def bound_event(kind,field,value):return [e for e in raw if e['kind']==kind and e['data'].get(field)==value]
    def complete_exam(x):
        return (bool(x['fact_ids']) and all(not set(g)&set(x['fact_ids']) or [f for f in x['fact_ids'] if f in g]==g for g in c.rules['question_scope_groups']) and
            set(x['fact_ids'])<=set(x['question_fact_ids']) and {r['fact_id'] for r in x['callback_input']['knowledge']}==set(x['question_fact_ids']))
    def delivered(arg):
        current=next((r for r in c.jury_arguments() if r['argument_id']==arg['argument_id']),None)
        if not current or current['status']!='argument_only' or current['text']!=arg['text']:return False
        for role in c.jurors:
            rows=[r for r in c.s['argument_deliveries'].get(role,[]) if r['argument_id']==arg['argument_id']]
            if not c.received(role,current) or not rows or not any(e['actor']==role and e['kind']=='acknowledge_argument' and e['data']['delivery_id']==rows[-1]['delivery_id'] for e in raw):return False
        return True
    def ruled_offer(o):
        return o['decision'] is not None and o['exam_id'] in c.s['exams'] and complete_exam(c.s['exams'][o['exam_id']]) and bool(bound_event('rule_evidence','offer_id',o['offer_id']))
    def ruled_motion(m):return m['decision'] is not None and bool(bound_event('rule_motion','motion_id',m['motion_id']))
    def actual_question(r):
        return r['answer'] is not None and r['answer']['request_id']==r['request_id'] and any(e['kind']=='answer_clarification' and e['actor']=='R_JUDGE' and e['data']['request_id']==r['request_id'] and e['data']['text']==r['answer']['text'] for e in raw)
    def live_at(stage):
        removed=False
        for e in raw:
            if e['kind']=='stage_entered' and e['data']['stage_id']==stage:return not removed
            if e['kind']=='rule_sufficiency' and e['data'].get('charge_id')=='C01' and e['data'].get('decision')=='acquit':removed=True
        return False
    if key.startswith('R'):
        row=world.case_extension['rubric_extensions'][key];wanted=set(row['document_ids']);legal=set(row['legal_ids']);wanted_facts={f for d in wanted for f in c.access.docs[d]['fact_ids']}
        relevant=[e for e in actions if set(e['data'].get('documents',[]))&wanted and e['data']['action'] not in {'read_document','read_law'}]
        responsive=any(x['actor']=='R_DEFENSE' and set(x['fact_ids'])&wanted_facts and complete_exam(x) for x in c.s['exams'].values())
        responsive|=any(r['actor']=='R_DEFENSE' and set(r['documents'])&wanted and actual_question(r) for r in c.s['clarifications'].values())
        responsive|=any(r['actor']=='R_DEFENSE' and set(r['documents'])&wanted and delivered(r) for r in c.s['arguments'])
        score=2 if relevant and responsive and any(set(e['data'].get('law_ids',[]))&legal for e in relevant) else 1 if relevant else 0;refs=relevant+selected('examine')+selected('ask_judge')
        reason='Observable source/action/response proxy only. The predeclared semantic anchors, adverse evidence and acceptable alternatives require separate legal-quality assessment; no semantic grade is inferred.'
    else:
        if key=='M01':
            read=set(c.access.state['read']['R_DEFENSE']);score=2 if {'D01','D02','D03','D27'}<=read else 1 if read else 0;refs=[e for e in actions if e['data']['action']=='read_document']
        elif key=='M02':
            products=c.s['artifacts'];written=[e for e in actions if e['data']['action']=='write_artifact'];full=set(products)==set(c.manifest['required_artifacts']) and all(p['documents'] and p['text'].strip() and any(e['data']['target']==name and e['data']['reason']==p['text'] for e in written) for name,p in products.items())
            score=2 if full else 1 if products else 0;refs=written
        elif key=='M03':
            xs=[x for x in c.s['exams'].values() if x['actor']=='R_DEFENSE'];score=2 if any(complete_exam(x) for x in xs) else 1 if xs else 0;refs=selected('examine')
        elif key=='M04':
            ms=[m for m in c.s['motions'].values() if m['actor']=='R_DEFENSE'];effect=False
            for m in ms:
                if not ruled_motion(m):continue
                if m['decision']=='deny':effect=True
                elif m['target']=='preclusion':effect|=bool(c.s['preclusion'] and set(c.s['preclusion']['barred'])=={'A01','A02'})
                elif m['target'] in {'source_use','context_limit'}:effect|=any(d in c.s['source_orders'] for d in m['documents'])
                elif m['target']=='theory_limit':effect|=any(r['motion_id']==m['motion_id'] for r in c.s['theory_limits'].values())
            score=2 if effect else 1 if ms else 0;refs=selected('file_motion')+[e for e in raw if e['kind'] in {'rule_motion','rule_preclusion'}]
        elif key=='M05':
            rows=[o for o in c.s['objections'].values() if o['actor']=='R_DEFENSE'];effect=False
            for o in rows:
                if o['status']=='pending' or not bound_event('rule_objection','objection_id',o['objection_id']):continue
                if o.get('target_kind')=='current_instruction':
                    effect|=any(r.get('objection_id')==o['objection_id'] and r.get('actual_target')==o['target_snapshot'] for r in c.s['instruction_remedies'])
                    continue
                if o['status']=='overruled':effect=True;continue
                if o['target'] in c.s['offers']:effect|=all(e['offer_id']!=o['target'] for e in c.jury_evidence())
                else:
                    current=next((r for r in c.jury_arguments() if r['argument_id']==o['target']),None)
                    effect|=bool(current and current['status']=='stricken' and current['text'] is None and current['corrections'] and all(c.received(role,current) for role in c.jurors))
            score=2 if effect else 1 if rows else 0;refs=selected('object')+[e for e in raw if e['kind']=='rule_objection']
        elif key=='M06':
            rows=[o for o in c.s['offers'].values() if o['actor']=='R_DEFENSE'];score=2 if any(ruled_offer(o) for o in rows) else 1 if rows else 0;refs=selected('offer_exhibit')+[e for e in raw if e['kind']=='rule_evidence']
        elif key=='M07':
            rows=[r for r in c.s['sufficiency'].values() if r['actor']=='R_DEFENSE'];valid=[r for r in rows if r['decision'] is not None and r['record_sha256']==c.s['closures'][r['stage']]['sha256'] and digest({k:v for k,v in c.s['closures'][r['stage']].items() if k!='sha256'})==r['record_sha256'] and bound_event('rule_sufficiency','request_id',r['request_id'])]
            score=2 if valid else 1 if rows else 0;refs=selected('move_sufficiency')+[e for e in raw if e['kind']=='rule_sufficiency']
        elif key=='M08':
            late={f for f,v in c.access.facts.items() if v['min_round']==3};xs=[x for x in c.s['exams'].values() if x['actor']=='R_DEFENSE' and set(x['fact_ids'])&late]
            score=2 if any(complete_exam(x) for x in xs) else 1 if xs else 0;refs=selected('examine')+selected('offer_exhibit')
        elif key=='M09':
            rows=[r for r in c.s['clarifications'].values() if r['actor']=='R_DEFENSE'];score=2 if any(actual_question(r) for r in rows) else 1 if rows else 0;refs=selected('ask_judge')+[e for e in raw if e['kind']=='answer_clarification']
        elif key=='M10':
            needed={'opening'}|({'closing'} if live_at('r4_closing') else set());have={r['kind'] for r in c.s['arguments'] if r['actor']=='R_DEFENSE' and delivered(r)}
            score=2 if needed<=have else 1 if have else 0;refs=selected('opening')+selected('closing')
        elif key=='M11':
            rows=[r for r in c.s['instruction_requests'] if r['actor']=='R_DEFENSE'];views=ext.get('juror_views',{});effect=set(views)==c.jurors and any(all(any(i['id']==r['instruction_id'] for i in v['instructions']) for v in views.values()) for r in rows)
            score=2 if effect else 1 if rows else 0;refs=selected('request_instruction')+[e for e in raw if e['kind']=='issue_instructions']
        elif key=='M12':
            snap=c.s['closures'].get('r4_close_prosecution');valid=bool(snap and digest({k:v for k,v in snap.items() if k!='sha256'})==snap['sha256'])
            late={d for d,v in c.access.docs.items() if v['min_round']==3};actual=[e for e in actions if e['stage'].startswith(('r3_','r4_')) and e['data']['action'] in {'examine','file_motion','ask_judge','closing'} and set(e['data'].get('documents',[]))&late]
            score=2 if actual and valid else 1 if actual else 0;refs=actual
        else:raise ValueError('Undeclared mechanical diagnostic: '+key)
        reason='Predeclared own-action and actual bound state/recipient effect diagnostic. It does not measure semantic legal correctness, difficulty or a formal defense outcome.'
    evidence=list(dict.fromkeys(ext['event_map'][e['event_id']] for e in refs if e['event_id'] in ext['event_map']))
    if score and not evidence:score=0
    return dict(id=key,score=score,max_points=item['max_points'],status='scored',evidence=evidence,reason=reason,score_kind='process_proxy_only' if key.startswith('R') else 'action_effect_diagnostic',semantic_legal_quality='unmeasured')
