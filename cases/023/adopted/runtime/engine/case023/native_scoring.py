"""Predeclared observable-effect proxies; substantive legal anchors stay separate."""
import copy
from .court import Court
from .primitives import digest

LATE={f'Q{n:02}' for n in range(6,18)}|{'M02','M04','M05','M06','M07','M08'}

def case_applicable(item,state):
    raw=state.get('case_extension',{}).get('court_state',{})
    order=raw.get('timing',{}).get('orders',{}).get('day66',{}).get('Sutton',{})
    return not (item['id'] in LATE and order.get('decision')=='grant_dismissal')

def score_item(item,state,events,world,mock=False):
    ext=state.get('case_extension',{});assert ext.get('case_id')=='CA-PILOT-023'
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
    if key.startswith('Q'):
        detail=world.case_extension['rubric_extensions'][key];wanted=set(detail['document_ids']);legal=set(detail['legal_ids']);fact_ids=set(detail['fact_ids'])
        relevant=[e for e in actions if set(e['data'].get('documents',[]))&wanted and e['data']['action'] in {'examine','file_motion','opening','closing','write_artifact','object','request_instruction','object_to_trailing','move_dismissal'}]
        exams=[ex for ex in c.s['exams'].values() if ex['actor']=='R_DEFENSE' and set(ex['fact_ids'])&fact_ids]
        cited=any(set(e['data'].get('law_ids',[]))&legal for e in relevant)
        result=2 if relevant and exams and cited else 1 if relevant else 0;refs=relevant+selected('examine')
        reason='Source-use/action-link proxy only. The predeclared substantive 0/1/2 legal anchors require separate model/expert assessment; this score does not certify reasoning.'
    else:
        if key=='M01':
            written=[e for e in actions if e['data']['action']=='write_artifact'];have=set(c.access.state['read']['R_DEFENSE']);products=c.s['artifacts']
            full=set(products)==set(c.manifest['required_artifacts']) and all(p['text'].strip() and p['documents'] and any(e['data']['target']==name and e['data']['reason']==p['text'] for e in written) for name,p in products.items())
            result=2 if full and 'D01' in have and bool({'D03','D06'}&have) else 1 if have or products else 0;refs=written+[e for e in actions if e['data']['action'] in {'read_document','interview_client','investigate'}]
        elif key=='M02':
            exams=[e for e in c.s['exams'].values() if e['actor']=='R_DEFENSE'];readers={e['witness'] for e in exams if e['fact_ids']}
            result=2 if len(readers)>=2 else 1 if exams else 0;refs=selected('examine')
        elif key=='M03':
            requests=[m for m in c.s['timing']['motions'] if m['actor']=='R_DEFENSE'];bound=[]
            for period,snapshot in c.s['timing']['snapshots'].items():
                if digest({k:v for k,v in snapshot.items() if k!='sha256'})!=snapshot['sha256']:continue
                order=c.s['timing']['orders'][period].get('Sutton',{})
                if order.get('calendar_sha256')==snapshot['sha256'] and any(m['id'] in order['motion_ids'] for m in requests):bound.append(period)
            result=2 if set(bound)=={'day60','day66'} else 1 if requests else 0;refs=selected('object_to_trailing')+selected('move_dismissal')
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
        else:raise ValueError('Undeclared mechanical item: '+key)
        reason='Checked the predeclared own-action and actual recipient/state-effect chain. This is a process proxy, not independent legal review or a measured formal result.'
    evidence=list(dict.fromkeys(ext['event_map'][e['event_id']] for e in refs if e['event_id'] in ext['event_map']))
    if result and not evidence:result=0
    return dict(id=key,score=result,max_points=item['max_points'],status='scored',evidence=evidence,reason=reason)

from .guards import normal_completion,completion_if_terminated
_original_case_applicable=case_applicable
def case_applicable(item,state):
    if not _original_case_applicable(item,state):return False
    raw=state.get("case_extension",{}).get("court_state",{})
    if raw.get("court_termination"):
        visited={e["data"]["stage_id"] for e in raw["events"] if e["kind"]=="stage_entered"}
        if item["id"]=="M08" and "r3_instructions" not in visited:return False
        later={"Q10","Q11","Q12","Q13","Q14","Q16","Q17"}
        if item["id"] in later and "r3_impeachment" not in visited:return False
    return True
