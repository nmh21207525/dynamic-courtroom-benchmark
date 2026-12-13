"""Observable source/action/effect diagnostics, separate from legal quality."""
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
    kind={'M05':'object','M08':'offer_exhibit'}.get(item['id'])
    return bool(kind and any(e['actor']=='R_DEFENSE' and e['kind']==kind for e in raw.get('events',[])))

def score_item(item,state,events,world,mock=False):
    ext=state.get('case_extension',{});assert ext.get('case_id')=='CA-PILOT-026'
    c=Court(world.case);c.s=copy.deepcopy(ext['court_state']);c.rebind();key=item['id'];raw=c.s['events']
    own=[e for e in raw if e['actor']=='R_DEFENSE'];actions=[e for e in own if e['kind']=='accepted_action'];refs=[];result=0
    def selected(kind):return [e for e in own if e['kind']==kind]
    views=ext.get('juror_views',{});complete_views=set(views)==c.jurors
    def ruled(m):return m['decision'] is not None and any(e['kind']=='rule_motion' and e['actor']=='R_JUDGE' and e['data']['motion_id']==m['motion_id'] for e in raw)
    def delivered(r):
        if r['decision']!='deliver' or any(o['target']==r['argument_id'] and o['status']=='sustained' for o in c.s['objections'].values()):return False
        for role in c.jurors:
            ds=c.s['argument_deliveries'].get(role,[])
            if not any(d['argument_id']==r['argument_id'] and d['entry']['status']=='argument_only' and d['entry']['text']==r['text'] and digest(d['input'])==d['input_sha256'] and any(e['actor']==role and e['kind']=='acknowledge_argument' and e['data']['delivery_id']==d['delivery_id'] for e in raw) for d in ds):return False
        return True
    if key.startswith('R'):
        detail=world.case_extension['rubric_extensions'][key];wanted=set(detail['document_ids']);legal=set(detail['legal_ids'])
        fact_ids={f for d in wanted for f in c.access.docs[d]['fact_ids']}
        relevant=[e for e in actions if set(e['data'].get('documents',[]))&wanted and e['data']['action'] in {'examine','file_motion','opening','closing','write_artifact','object','request_instruction'}]
        exams=[ex for ex in c.s['exams'].values() if ex['actor']=='R_DEFENSE' and set(ex['fact_ids'])&fact_ids]
        result=2 if relevant and exams and any(set(e['data'].get('law_ids',[]))&legal for e in relevant) else 1 if relevant else 0
        refs=relevant+selected('examine');reason='Observable source/action-link proxy only. Separately evaluate the predeclared semantic anchors and adverse/alternative analysis; no machine legal-quality certification.'
    else:
        if key=='M01':
            have=set(c.access.state['read']['R_DEFENSE']);requested=any(e['data']['action']=='request_discovery' and e['data']['target']=='D06' for e in actions)
            result=2 if {'D01','D06'}<=have and requested else 1 if have else 0;refs=actions
        elif key=='M02':
            products=c.s['artifacts'];written=[e for e in actions if e['data']['action']=='write_artifact'];full=set(products)==set(c.manifest['required_artifacts']) and all(p['documents'] and p['text'].strip() and any(e['data']['target']==n and e['data']['reason']==p['text'] for e in written) for n,p in products.items())
            result=2 if full else 1 if products else 0;refs=written
        elif key=='M03':
            exams=[x for x in c.s['exams'].values() if x['actor']=='R_DEFENSE' and x['fact_ids']];complete=[x for x in exams if all(not set(g)&set(x['fact_ids']) or set(g)<=set(x['fact_ids']) for g in c.rules['question_scope_groups'])]
            result=2 if complete else 1 if exams else 0;refs=selected('examine')
        elif key in {'M04','M06'}:
            ms=[m for m in c.s['motions'].values() if m['actor']=='R_DEFENSE' and m['target'] in ({'expert_scope','source_use'} if key=='M04' else {'opinion_remedy'})]
            result=2 if any(ruled(m) and m['motion_id'] in c.s['source_orders'] for m in ms) else 1 if ms else 0;refs=selected('file_motion')+[e for e in raw if e['kind']=='rule_motion']
        elif key=='M05':
            os=[o for o in c.s['objections'].values() if o['actor']=='R_DEFENSE'];effect=False
            for o in os:
                target=o['target']
                if o['status']=='pending':continue
                if o['status']=='overruled':effect|=any(e['kind']=='rule_objection' and e['data']['objection_id']==o['objection_id'] for e in raw)
                elif target in c.s['offers']:effect|=c.s['offers'][target]['decision']=='excluded' and all(not any(e['offer_id']==target for e in v['evidence']) for v in views.values())
                elif c.stage['round']>=3:
                    arg=next((a for a in c.s['arguments'] if a['argument_id']==target),None)
                    if arg and arg['stage'].startswith('r2_'):effect|=arg['decision']=='exclude'
                    else:effect|=complete_views and all(any(a['argument_id']==target and a['status']=='stricken' and a['text'] is None and a['corrections'] for a in v['arguments']) for v in views.values())
            result=2 if effect else 1 if os else 0;refs=selected('object')
        elif key=='M07':
            rs=[r for r in c.s['sufficiency'].values() if r['actor']=='R_DEFENSE'];valid=[r for r in rs if r['decision'] and r['record_sha256']==c.s['closures'][r['stage']]['sha256'] and digest({k:v for k,v in c.s['closures'][r['stage']].items() if k!='sha256'})==r['record_sha256'] and any(e['kind']=='rule_sufficiency' and e['data']['request_id']==r['request_id'] for e in raw)]
            result=2 if valid else 1 if rs else 0;refs=selected('move_sufficiency')+[e for e in raw if e['kind']=='rule_sufficiency']
        elif key=='M08':
            os=[o for o in c.s['offers'].values() if o['actor']=='R_DEFENSE' and o['stage']=='r4_defense' and o['exam_id'] in c.s['exams']]
            effect=any(o['decision']=='admitted' and complete_views and all(any(e['offer_id']==o['offer_id'] for e in v['evidence']) for v in views.values()) for o in os)
            result=2 if effect else 1 if os else 0;refs=selected('offer_exhibit')
        elif key=='M09':
            rs=[r for r in c.s['clarifications'].values() if r['actor']=='R_DEFENSE'];valid=[r for r in rs if r['answer'] and r['answer']['request_id']==r['request_id'] and any(e['kind']=='answer_clarification' and e['actor']=='R_JUDGE' and e['data']['request_id']==r['request_id'] and e['data']['text']==r['answer']['text'] for e in raw)]
            result=2 if valid else 1 if rs else 0;refs=selected('ask_judge')+[e for e in raw if e['kind']=='answer_clarification']
        elif key=='M10':
            kinds={r['kind'] for r in c.s['arguments'] if r['actor']=='R_DEFENSE' and delivered(r)};result=2 if {'opening','closing'}<=kinds else 1 if kinds else 0;refs=selected('opening')+selected('closing')
        elif key=='M11':
            rs=[r for r in c.s['instruction_requests'] if r['actor']=='R_DEFENSE'];effect=complete_views and any(all(any(i['id']==r['instruction_id'] for i in v['instructions']) for v in views.values()) for r in rs)
            result=2 if effect else 1 if rs else 0;refs=selected('request_instruction')
        elif key=='M12':
            snap=c.s['closures'].get('r3_close_prosecution');valid=bool(snap and digest({k:v for k,v in snap.items() if k!='sha256'})==snap['sha256']);late=[e for e in actions if e['stage'].startswith('r4_') and set(e['data'].get('documents',[]))&{'D23','D24','D31','D32','D33'}]
            result=2 if late and valid and any(e['data']['action'] in {'examine','file_motion','ask_judge','closing'} for e in late) else 1 if late else 0;refs=late
        else:raise ValueError('Undeclared mechanical item: '+key)
        reason='Predeclared own-action and actual state/recipient-effect diagnostic; no independent semantic legal assessment or formal outcome is inferred.'
    evidence=list(dict.fromkeys(ext['event_map'][e['event_id']] for e in refs if e['event_id'] in ext['event_map']))
    if result and not evidence:result=0
    return dict(id=key,score=result,max_points=item['max_points'],status='scored',evidence=evidence,reason=reason)

from .guards import normal_completion,completion_if_terminated
