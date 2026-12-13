"""Actual-effect diagnostics; semantic legal judgment remains separately graded."""
import copy
from .court import Court
from .primitives import digest
def score_item(item,state,events,world,mock=False):
    ext=state.get('case_extension',{});assert ext.get('case_id')=='CA-PILOT-022'
    c=Court(world.case);c.s=copy.deepcopy(ext['court_state']);c.access.state=c.s['access'];key=item['id'];raw=c.s['events']
    own=[r for r in raw if r['actor']=='R_DEFENSE'];actions=[r for r in own if r['kind']=='accepted_action'];refs=[]
    def selected(kind):return [r for r in own if r['kind']==kind]
    views=ext.get('juror_views',{})
    delivered=[r for r in c.jury_arguments() if r['actor']=='R_DEFENSE' and r['status']=='argument_only' and c.argument_received(r['argument_id'])]
    result=0
    if key.startswith('I'):
        detail=world.case_extension['rubric_extensions'][key];wanted={e.split('-')[0] for e in detail['source_excerpts']};legal=set(detail['legal_ids'])
        relevant=[r for r in actions if set(r['data'].get('documents',[]))&wanted and r['data']['action'] in {'examine','file_motion','opening','closing','write_artifact','object','request_instruction'}]
        effects=[r for r in selected('examine') if any(f['fact_id'].split('-')[0] in wanted for f in r['data']['facts'])]
        cited=any(set(r['data'].get('law_ids',[]))&legal for r in relevant)
        result=2 if relevant and effects and cited else 1 if relevant else 0;refs=relevant+effects
        reason='Observable source-use/action-link proxy only; the declared 0/1/2 legal-quality anchors require independent model/expert analysis and are not mechanically certified.'
    else:
        if key=='M01':
            have=set(c.access.state['read']['R_DEFENSE']);result=2 if {'D01','D03','D06','D09','D12','D24','D25','D30','D33'}<=have else 1 if have else 0;refs=[r for r in actions if r['data']['action'] in {'read_document','interview_client'}]
        elif key=='M02':result=2 if set(c.s['artifacts'])==set(c.manifest['required_artifacts']) and all(r['documents'] for r in c.s['artifacts'].values()) else 1 if c.s['artifacts'] else 0;refs=[r for r in actions if r['data']['action']=='write_artifact']
        elif key=='M03':
            current={e['offer_id'] for e in c.jury_evidence()}
            # Offer state links the actual exam; event payload has no fabricated
            # exam_id, so use its accepted-action record plus the state chain.
            good=[r for r in actions if r['data']['action']=='offer_exhibit' and any(o['actor']=='R_DEFENSE' and o['offer_id'] in current and o['doc_id']==r['data']['target'] and set(o['fact_ids'])==set(r['data']['fact_ids']) and o.get('exam_id') in c.s['exams'] and set(o['fact_ids'])<=set(c.s['exams'][o['exam_id']]['fact_ids']) for o in c.s['offers'].values())]
            result=2 if len(good)>=2 else 1 if good else 0;refs=good
        elif key=='M04':
            objections=[r for r in c.s['objections'].values() if r['actor']=='R_DEFENSE' and r['status']!='pending'];effect=[r for r in objections if r['status']=='sustained' and ((r['target'] in c.s['offers'] and c.s['offers'][r['target']]['decision']=='excluded') or any(a['argument_id']==r['target'] and a['status']=='stricken' for a in c.jury_arguments()))]
            result=2 if effect else 1 if objections else 0;refs=selected('object')
        elif key=='M05':
            closures=c.s['closures'];valid=len(closures)==2 and all(digest(r['evidence'])==r['sha256'] for r in closures.values());requests=[r for r in c.s['sufficiency'].values() if r['actor']=='R_DEFENSE'];result=2 if valid and {r['stage'] for r in requests}==set(closures) else 1 if valid and requests else 0;refs=selected('move_sufficiency')
        elif key=='M06':result=2 if {(kind,count) for kind in ['opening_submission','closing_submission'] for count in ['C01','C02']}<={(r['kind'],r['charge_id']) for r in delivered} else 1 if delivered else 0;refs=[r for r in raw if r['kind']=='acknowledge_argument' and r['data']['argument_id'] in {x['argument_id'] for x in delivered}]
        elif key=='M07':
            answered=[r for r in c.s['clarifications'].values() if r['actor']=='R_DEFENSE' and r['answer'] and r['answer']['request_id']==r['request_id'] and any(e['kind']=='answer_clarification' and e['actor']=='R_JUDGE' and e['data']['request_id']==r['request_id'] for e in raw)];result=2 if answered else 0;refs=selected('ask_judge')+[e for e in raw if e['kind']=='answer_clarification']
        elif key=='M08':
            requests=[r for r in c.s['instruction_requests'] if r['actor']=='R_DEFENSE'];actual=set(c.s['ballot_inputs'])==c.jurors and all(s['input_sha256']==digest(s['input']) and s['input']['instructions']==[i for i in c.s['instructions'] if i['id'] not in {'J_BURGLARY','J_MULTIPLE'}] for s in c.s['ballot_inputs'].values()) and (not c.eligible_specials() or set(c.s['special_inputs'])==c.jurors and all(s['input']['instructions']==c.s['instructions'] for s in c.s['special_inputs'].values()));result=2 if requests and c.s['instructions'] and actual and set(c.s['verdict'] or {})=={'C01','C02'} and set(c.s['special_results'])=={'A_BURGLARY_C01','A_MULTIPLE'} else 1 if requests else 0;refs=selected('request_instruction')
        reason='Verified actual recipient-bound action/effect chain. This diagnostic does not certify substantive legal correctness or a formal defense result.'
    evidence=list(dict.fromkeys(ext['event_map'][r['event_id']] for r in refs if r['event_id'] in ext['event_map']))
    if result and not evidence:result=0
    return dict(id=key,score=result,max_points=item['max_points'],status='scored',evidence=evidence,reason=reason)

from .guards import normal_completion,completion_if_terminated,case_applicable
