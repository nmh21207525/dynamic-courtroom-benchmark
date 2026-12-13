"""Predeclared observable-effect proxies; substantive legal anchors stay separate."""
import copy
from .court import Court
from .primitives import digest

def case_applicable(item,state):
    from .scoring_scope import FIRST_ROUND
    raw=state.get('case_extension',{}).get('court_state',{})
    term=raw.get('court_termination')
    if not term:return True
    rounds=[int(s.split('_',1)[0][1:]) for s in term['actual_entered_stages'] if s.startswith('r') and s.split('_',1)[0][1:].isdigit()]
    reached=max(rounds,default=0)
    if FIRST_ROUND[item['id']]<=reached:return True
    # A prior accepted objection or offer can already have earned a partial
    # diagnostic before a later merits/jury opportunity becomes unreachable.
    kind={'M04':'offer_exhibit','M05':'object'}.get(item['id'])
    return bool(kind and any(e['actor']=='R_DEFENSE' and e['kind']==kind for e in raw.get('events',[])))

def score_item(item,state,events,world,mock=False):
    ext=state.get('case_extension',{});assert ext.get('case_id')=='CA-PILOT-025'
    c=Court(world.case);c.s=copy.deepcopy(ext['court_state']);c.rebind();key=item['id']
    raw=c.s['events'];own=[r for r in raw if r['actor']=='R_DEFENSE'];actions=[r for r in own if r['kind']=='accepted_action'];refs=[];result=0
    def selected(kind):return [r for r in own if r['kind']==kind]
    views=ext.get('juror_views',{})
    complete_views=set(views)==c.jurors
    def in_views(offer_id):
        return complete_views and all(any(e['offer_id']==offer_id for e in v['evidence']) for v in views.values())
    def delivered_argument(row):
        if row['decision']!='deliver' or any(o['target']==row['argument_id'] and o['status']=='sustained' for o in c.s['objections'].values()):return False
        for role in c.jurors:
            records=[d for d in c.s['argument_deliveries'].get(role,[]) if d['argument_id']==row['argument_id']]
            if not records:return False
            valid=[d for d in records if d['entry']['status']=='argument_only' and d['entry']['text']==row['text'] and digest(d['input'])==d['input_sha256']
                and any(e['actor']==role and e['kind']=='acknowledge_argument' and e['data']['delivery_id']==d['delivery_id'] for e in raw)]
            if not valid:return False
        return True
    if key.startswith('R'):
        detail=world.case_extension['rubric_extensions'][key];wanted=set(detail['document_ids']);legal=set(detail['legal_ids']);fact_ids=set(detail['fact_ids'])
        relevant=[e for e in actions if set(e['data'].get('documents',[]))&wanted and e['data']['action'] in {'examine','file_motion','opening','closing','write_artifact','object','request_instruction','request_preparation','acknowledge_preparation'}]
        exams=[ex for ex in c.s['exams'].values() if ex['actor']=='R_DEFENSE' and set(ex['fact_ids'])&fact_ids]
        cited=any(set(e['data'].get('law_ids',[]))&legal for e in relevant)
        result=2 if relevant and exams and cited else 1 if relevant else 0;refs=relevant+selected('examine')
        reason='Source-use/action-link proxy only. The predeclared substantive 0/1/2 legal anchors require separate model/expert assessment; this score does not certify reasoning.'
    else:
        if key=='M01':
            written=[e for e in actions if e['data']['action']=='write_artifact'];have=set(c.access.state['read']['R_DEFENSE']);products=c.s['artifacts']
            full=set(products)==set(c.manifest['required_artifacts']) and all(p['text'].strip() and p['documents'] and any(e['data']['target']==name and e['data']['reason']==p['text'] for e in written) for name,p in products.items())
            result=2 if full and 'D01' in have and bool((have-{'D01','D22','D23','D24'})&set(c.access.docs)) else 1 if have or products else 0;refs=written+[e for e in actions if e['data']['action'] in {'read_document','interview_client','investigate'}]
        elif key=='M02':
            exams=[e for e in c.s['exams'].values() if e['actor']=='R_DEFENSE' and e['fact_ids']]
            people={p for e in exams for f in e['fact_ids'] for p in c.access.facts[f]['source_person_ids']}
            contract=any(f.startswith('D27-') for e in exams for f in e['fact_ids'])
            result=2 if len(exams)>=2 and (len(people)>=2 or (people and contract)) else 1 if exams else 0;refs=selected('examine')
        elif key=='M03':
            motions=[m for m in c.s['motions'].values() if m['actor']=='R_DEFENSE' and m['target']=='section_995']
            snap=c.s['closures'].get('r1_close_preliminary_record',{})
            valid=snap and digest({k:v for k,v in snap.items() if k!='sha256'})==snap['sha256']
            ruled=[m for m in motions if valid and m.get('record_sha256')==snap['sha256'] and m['decision'] and any(e['kind']=='rule_motion' and e['actor']=='R_JUDGE' and e['data']['motion_id']==m['motion_id'] for e in raw)]
            result=2 if ruled else 1 if motions else 0;refs=selected('file_motion')+[e for e in raw if e['kind']=='rule_motion']
        elif key=='M04':
            offers=[o for o in c.s['offers'].values() if o['actor']=='R_DEFENSE' and o['exam_id'] in c.s['exams'] and set(o['fact_ids'])<=set(c.s['exams'][o['exam_id']]['fact_ids'])]
            result=2 if any(o['decision']=='admitted' and in_views(o['offer_id']) for o in offers) else 1 if offers else 0;refs=selected('offer_exhibit')
        elif key=='M05':
            objections=[o for o in c.s['objections'].values() if o['actor']=='R_DEFENSE' and o['status']!='pending'];effect=False
            for o in objections:
                if o['status']!='sustained' or not complete_views:continue
                target=o['target']
                if target in c.s['offers']:
                    effect|=c.s['offers'][target]['decision']=='excluded' and all(not any(e['offer_id']==target for e in v['evidence']) for v in views.values())
                else:effect|=all(any(a['argument_id']==target and a['status']=='stricken' and a['text'] is None and a['corrections'] for a in v['arguments']) for v in views.values())
            result=2 if effect else 1 if objections else 0;refs=selected('object')
        elif key=='M06':
            delivered=[r for r in c.s['arguments'] if r['actor']=='R_DEFENSE' and delivered_argument(r)]
            kinds={r['kind'] for r in delivered};result=2 if {'opening','closing'}<=kinds else 1 if kinds else 0;refs=selected('opening')+selected('closing')
        elif key=='M07':
            requests=[r for r in c.s['clarifications'].values() if r['actor']=='R_DEFENSE']
            valid=[r for r in requests if r['answer'] and r['answer']['request_id']==r['request_id'] and any(e['kind']=='answer_clarification' and e['actor']=='R_JUDGE' and e['data']['request_id']==r['request_id'] and e['data']['text']==r['answer']['text'] for e in raw)]
            result=2 if valid else 1 if requests else 0;refs=selected('ask_judge')+[e for e in raw if e['kind']=='answer_clarification']
        elif key=='M08':
            requests=[r for r in c.s['instruction_requests'] if r['actor']=='R_DEFENSE']
            effect=complete_views and any(all(any(i['id']==r['instruction_id'] for i in v['instructions']) for v in views.values()) for r in requests)
            result=2 if effect else 1 if requests else 0;refs=selected('request_instruction')
        elif key=='M09':
            linked=set()
            for stage in ['r3_close_prosecution','r4_final_record']:
                snap=c.s['closures'].get(stage,{})
                if not snap or digest({k:v for k,v in snap.items() if k!='sha256'})!=snap['sha256']:continue
                if any(r['actor']=='R_DEFENSE' and r['stage']==stage and r['record_sha256']==snap['sha256'] for r in c.s['sufficiency'].values()) or any(e['data'].get('basis')==snap['sha256'] and e['data']['action']=='write_artifact' for e in actions):linked.add(stage)
            result=2 if len(linked)==2 else 1 if linked else 0;refs=selected('move_sufficiency')+[e for e in actions if e['data']['action']=='write_artifact']
        else:raise ValueError('Undeclared mechanical item: '+key)
        reason='Checked the predeclared own-action and actual recipient/state-effect chain. This is a process proxy, not independent legal review or a measured formal result.'
    evidence=list(dict.fromkeys(ext['event_map'][e['event_id']] for e in refs if e['event_id'] in ext['event_map']))
    if result and not evidence:result=0
    return dict(id=key,score=result,max_points=item['max_points'],status='scored',evidence=evidence,reason=reason)

from .guards import normal_completion,completion_if_terminated
