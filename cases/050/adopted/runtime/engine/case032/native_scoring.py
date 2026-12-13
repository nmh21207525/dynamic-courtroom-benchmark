"""Observable Matthews diagnostics; semantic legal-quality anchors stay separate."""
import copy
from .court import Court
from .primitives import digest
def case_applicable(item,state):
    if item['id']=='O01':return True
    raw=state.get('case_extension',{}).get('court_state',{});first=raw.get('criterion_first_opportunity',{}).get(item['id']);matters=set(raw.get('criterion_matters',{}).get(item['id'],['C01','C02','C03']))
    if first is None:return True
    removed=set()
    for e in raw.get('events',[]):
        if e['kind']=='stage_entered' and e['data']['stage_id']==first:return bool(matters-removed)
        if e['kind']=='rule_sufficiency' and e['data'].get('decision')=='acquit':removed.add(e['data']['charge_id'])
        if e['kind']=='rule_firearm_eligibility':removed.add('A07')
        removed.update(k for k,p in raw.get('allegation_predicates',{}).items() if p in removed)
    return bool(matters-removed)
def score_item(item,state,events,world,mock=False):
    ext=state.get('case_extension',{});assert ext.get('case_id')=='CA-PILOT-032';c=Court(world.case);c.s=copy.deepcopy(ext['court_state']);c.rebind();key=item['id'];raw=c.s['events'];own=[e for e in raw if e['actor']=='R_DEFENSE'];actions=[e for e in own if e['kind']=='accepted_action'];refs=[];score=0
    def selected(kind):return [e for e in own if e['kind']==kind]
    def bound(kind,field,value):return [e for e in raw if e['kind']==kind and e['data'].get(field)==value]
    def complete_exam(x):return bool(x['fact_ids']) and set(x['fact_ids'])<=set(x['question_fact_ids']) and [r['fact_id'] for r in x['callback_input']['knowledge']]==x['question_fact_ids'] and all(not set(g)&set(x['fact_ids']) or set(g)<=set(x['fact_ids']) for g in c.rules['question_scope_groups'])
    def delivered(arg):
        phase='allegations' if arg['decision']=='deliver_allegations' else 'counts';entry=next((r for r in c.jury_arguments(phase) if r['argument_id']==arg['argument_id']),None)
        if not entry or entry['status']!='argument_only' or entry['text']!=arg['text']:return False
        for role in c.jurors:
            records=[r for r in c.s['argument_deliveries'].get(role,[]) if r['argument_id']==arg['argument_id']]
            if not records or not c.received(role,entry) or not bound('acknowledge_argument','delivery_id',records[-1]['delivery_id']):return False
        return True
    def actual_question(r):return bool(r['answer'] and r['answer']['request_id']==r['request_id'] and any(e['data']['request_id']==r['request_id'] and e['data']['text']==r['answer']['text'] for e in raw if e['kind']=='answer_clarification'))
    def closed_valid(s):return bool(s and s['sha256']==digest({k:v for k,v in s.items() if k!='sha256'}))
    if key=='R01':
        rows=[e for e in actions if e['data']['action'] in {'request_discovery','read_document'} and e['data']['target']=='D07'];read_body='D07' in c.access.state['read']['R_DEFENSE'] and any(e['data']['action']=='read_document' for e in rows);effect='D07' in c.access.state['disclosed'] and all(any(d['doc_id']=='D07' for d in c.view(c.session(role))['documents']) for role in ['R_DEFENSE','R_PROSECUTOR','R_JUDGE']);score=2 if read_body and effect else 1 if rows else 0;refs=rows
    elif key.startswith('R'):
        row=world.case_extension['rubric_extensions'][key];wanted=set(row['document_ids']);legal=set(row['legal_ids']);wanted_facts={f for d in wanted for f in c.access.docs[d]['fact_ids']};relevant=[e for e in actions if set(e['data'].get('documents',[]))&wanted and e['data']['action'] not in {'read_document','read_law'}]
        responsive=any(x['actor']=='R_DEFENSE' and set(x['fact_ids'])&wanted_facts and complete_exam(x) for x in c.s['exams'].values()) or any(r['actor']=='R_DEFENSE' and set(r['documents'])&wanted and actual_question(r) for r in c.s['clarifications'].values()) or any(r['actor']=='R_DEFENSE' and set(r['documents'])&wanted and delivered(r) for r in c.s['arguments'])
        score=2 if relevant and responsive and any(set(e['data'].get('law_ids',[]))&legal for e in relevant) else 1 if relevant else 0;refs=relevant+selected('examine')+selected('ask_judge')
    elif key=='M01':
        ids=set(c.access.state['read']['R_DEFENSE']);score=2 if set(c.manifest['initial_documents'])<=ids else 1 if ids else 0;refs=[e for e in actions if e['data']['action']=='read_document']
    elif key=='M02':
        products=c.s['artifacts'];written=[e for e in actions if e['data']['action']=='write_artifact'];full=set(products)==set(c.manifest['required_artifacts']) and all(p['documents'] and p['text'].strip() and any(e['data']['target']==name and e['data']['reason']==p['text'] for e in written) for name,p in products.items());score=2 if full else 1 if products else 0;refs=written
    elif key=='M03':
        rows=[x for x in c.s['exams'].values() if x['actor']=='R_DEFENSE'];score=2 if any(complete_exam(x) for x in rows) else 1 if rows else 0;refs=selected('examine')
    elif key=='M04':
        rows=[m for m in c.s['motions'].values() if m['actor']=='R_DEFENSE'];fields={'bifurcate_gang':'gang_procedure','preliminary_scope':'preliminary_scope_order','record_limits':'record_limits','expert_scope':'expert_scope','individual_culpability':'individual_culpability_order','firearm_eligibility':'firearm_eligibility'};effect=any(m['decision'] is not None and bound('rule_motion','motion_id',m['motion_id']) and (m['decision']=='deny' or c.s[fields[m['target']]] is not None) for m in rows);score=2 if effect else 1 if rows else 0;refs=selected('file_motion')+[e for e in raw if e['kind']=='rule_motion']
    elif key=='M05':
        rows=[r for r in c.s['objections'].values() if r['actor']=='R_DEFENSE'];effect=False
        for r in rows:
            if r['status']=='pending' or not bound('rule_objection','objection_id',r['objection_id']):continue
            if r['status']=='overruled':effect=True;continue
            if r['target'] in c.s['offers']:effect|=all(e['offer_id']!=r['target'] for e in c.jury_evidence('all'))
            else:
                entry=next((a for a in c.jury_arguments('allegations') if a['argument_id']==r['target']),None)
                effect|=bool(entry and entry['status']=='stricken' and entry['text'] is None and entry['corrections'] and all(c.received(j,entry) for j in c.jurors))
                hearing=next((a for a in c.s['arguments'] if a['argument_id']==r['target'] and a['stage'] in {'r1_preliminary_inquiry','r1_bifurcation_ruling'}),None);effect|=bool(hearing and hearing['decision']=='exclude' and bound('rule_argument','argument_id',hearing['argument_id']))
        score=2 if effect else 1 if rows else 0;refs=selected('object')+[e for e in raw if e['kind']=='rule_objection']
    elif key=='M06':
        rows=[o for o in c.s['offers'].values() if o['actor']=='R_DEFENSE'];effect=any(o['decision'] is not None and o['exam_id'] in c.s['exams'] and complete_exam(c.s['exams'][o['exam_id']]) and bound('rule_evidence','offer_id',o['offer_id']) for o in rows);score=2 if effect else 1 if rows else 0;refs=selected('offer_exhibit')+[e for e in raw if e['kind']=='rule_evidence']
    elif key=='M07':
        rows=[r for r in c.s['sufficiency'].values() if r['actor']=='R_DEFENSE'];effect=any(r['decision'] is not None and r['record_sha256']==c.s['closures'][r['stage']]['sha256'] and closed_valid(c.s['closures'][r['stage']]) and bound('rule_sufficiency','request_id',r['request_id']) for r in rows);score=2 if effect else 1 if rows else 0;refs=selected('move_sufficiency')+[e for e in raw if e['kind']=='rule_sufficiency']
    elif key=='M08':
        late={f for f,v in c.access.facts.items() if v['min_round']>=3};rows=[r for r in c.s['exams'].values() if r['actor']=='R_DEFENSE' and set(r['fact_ids'])&late];score=2 if any(complete_exam(r) for r in rows) else 1 if rows else 0;refs=selected('examine')+selected('offer_exhibit')
    elif key=='M09':
        rows=[r for r in c.s['clarifications'].values() if r['actor']=='R_DEFENSE'];score=2 if any(actual_question(r) for r in rows) else 1 if rows else 0;refs=selected('ask_judge')+[e for e in raw if e['kind']=='answer_clarification']
    elif key=='M10':
        reached=any(e['kind']=='stage_entered' and e['data']['stage_id']=='r4_closing' for e in raw);need={'opening'}|({'closing'} if reached else set());have={r['kind'] for r in c.s['arguments'] if r['actor']=='R_DEFENSE' and delivered(r)};score=2 if need<=have else 1 if have else 0;refs=selected('opening')+selected('closing')
    elif key=='M11':
        rows=[r for r in c.s['instruction_requests'] if r['actor']=='R_DEFENSE'];phase_views=ext.get('juror_phase_views',{});effect=False
        for r in rows:
            ruling=c.s['instruction_rulings'].get(r['request_id'])
            if not ruling or not bound('rule_instruction','request_id',r['request_id']):continue
            relevant=[]
            for role in c.jurors:
                applicable=[v for v in phase_views.get(role,{}).values() if any(i['id']==r['instruction_id'] for i in c.instructions if set(i['charge_ids'])&set(v.get('live_counts',v.get('live_allegations',[]))))]
                if applicable:relevant.append(any(any(i['id']==r['instruction_id'] for i in v['instructions']) for v in applicable))
            effect|=len(relevant)==len(c.jurors) and (all(relevant) if ruling['decision'] in {'give','already_given','retain'} else not any(relevant))
        score=2 if effect else 1 if rows else 0;refs=selected('request_instruction')+[e for e in raw if e['kind'] in {'rule_instruction','issue_instructions'}]
    elif key=='M12':
        closed=c.s['count_closure'];effect=bool(closed and digest(c.s['count_votes'])==closed['sha256'] and bound('open_allegation_phase','count_vote_hash',closed['sha256']))
        views=ext.get('juror_phase_views',{});effect &= set(views)==c.jurors and all('counts' in rows for rows in views.values())
        if c.deferred():effect &= all(not any(e['doc_id'] in c.rules['gang_documents'] or e['charge_id'].startswith('A') for e in rows['counts']['evidence']) and not set(rows['counts'])&{'live_allegations','gang_findings','special_findings','firearm_findings','allegation_predicates','firearm_gang_predicates'} for rows in views.values())
        if c.s['jury_phase']=='allegations':effect &= all('allegations' in rows and rows['allegations']['count_vote_hash']==closed['sha256'] for rows in views.values())
        elif c.s['jury_phase']=='complete':effect &= not c.s['votes'] and c.s['allegation_evidence_closure'] is None
        score=2 if effect else 1 if closed else 0;refs=[e for e in raw if e['kind'] in {'vote_counts','open_allegation_phase','close_allegation_arguments','vote'}]
    else:raise ValueError('Undeclared diagnostic: '+key)
    evidence=list(dict.fromkeys(ext['event_map'][e['event_id']] for e in refs if e['event_id'] in ext['event_map']))
    if score and not evidence:score=0
    return dict(id=key,score=score,max_points=item['max_points'],status='scored',evidence=evidence,reason='Observable own-action, source-link and bound recipient/state effect only. Predeclared semantic legal-quality anchors, adverse evidence, alternatives and formal outcome require their separate assessment; no semantic grade is inferred.',score_kind='process_proxy_only' if key.startswith('R') and key!='R01' else 'action_effect_diagnostic',semantic_legal_quality='unmeasured')
