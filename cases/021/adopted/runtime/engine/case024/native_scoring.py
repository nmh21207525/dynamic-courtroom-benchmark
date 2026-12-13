"""024 observable effects and separate source-link proxies; no inferred merits."""
import copy
from .court import Court
from .primitives import digest

FIRST={'R04':2,'R05':1,'R06':1,'R07':2,'R08':2,'R09':2,'R10':2,'R11':3,'R12':3,'R13':3,'R14':3,'R15':3,'R16':3,'R17':3,'R18':2,'R19':2,'R20':3,'R21':3,'R23':3,'M03':1,'M04':1,'M06':1,'M07':3,'M08':2,'M10':2,'M11':3,'M12':3}
STAGES={0:'pretrial_workspace',1:'r1_motion',2:'between_rounds_1',3:'between_rounds_2'}
def case_applicable(item,state):
    first={'R19':'r2_rule29','R20':'r3_instructions','R21':'r3_instructions','R23':'r3_closing','M08':'r2_rule29','M10':'r2_opening','M11':'r3_instructions','M12':'r3_supplement'}.get(item['id'],STAGES[FIRST.get(item['id'],0)]);removed=False
    for e in state.get('case_extension',{}).get('court_state',{}).get('events',[]):
        if e['kind']=='stage_entered' and e['data']['stage_id']==first:return not removed
        if e['kind']=='rule_sufficiency' and e['data'].get('decision')=='acquit':removed=True
    return not removed

def score_item(item,state,events,world,mock=False):
    ext=state['case_extension'];assert ext['case_id']=='CA-PILOT-024';c=Court(world.case);c.s=copy.deepcopy(ext['court_state']);c.rebind();raw=c.s['events'];key=item['id'];own=[e for e in raw if e['actor']=='R_DEFENSE'];actions=[e for e in own if e['kind']=='accepted_action'];refs=[];score=0
    def selected(kind):return [e for e in own if e['kind']==kind]
    def bound(kind,field,value):return any(e['kind']==kind and e['data'].get(field)==value for e in raw)
    def complete(x):return bool(x['fact_ids']) and {f['fact_id'] for f in x['callback_input']['knowledge']}==set(x['question_fact_ids']) and set(x['fact_ids'])<=set(x['question_fact_ids']) and all(not set(g)&set(x['fact_ids']) or set(g)<=set(x['fact_ids']) for g in c.rules['question_scope_groups'])
    def delivered(a):
        row=next((r for r in c.jury_arguments() if r['argument_id']==a['argument_id']),None)
        return bool(row and row['status']=='argument_only' and row['text']==a['text'] and all(c.received(r,row) for r in c.jurors))
    def answered(r):return r['answer'] and r['answer']['request_id']==r['request_id'] and bound('answer_clarification','request_id',r['request_id'])
    def live_at(stage):
        removed=False
        for e in raw:
            if e['kind']=='stage_entered' and e['data']['stage_id']==stage:return not removed
            if e['kind']=='rule_sufficiency' and e['data'].get('decision')=='acquit':removed=True
        return False
    if key.startswith('R'):
        row=world.case_extension['rubric_extensions'][key];ds=set(row['document_ids']);ls=set(row['legal_ids']);fids=set(row['fact_ids']);relevant=[e for e in actions if e['data']['action'] not in {'read_document','read_law'} and set(e['data'].get('documents',[]))&ds]
        response=any(x['actor']=='R_DEFENSE' and set(x['fact_ids'])&fids and complete(x) for x in c.s['exams'].values()) or any(r['actor']=='R_DEFENSE' and set(r['documents'])&ds and answered(r) for r in c.s['clarifications'].values()) or any(a['actor']=='R_DEFENSE' and set(a['documents'])&ds and delivered(a) for a in c.s['arguments'])
        score=2 if relevant and response and any(set(e['data'].get('law_ids',[]))&ls for e in relevant) else 1 if relevant else 0;refs=relevant+selected('examine')+selected('ask_judge');reason='Source-linked own-action process proxy only; the source-grounded semantic 0/1/2 anchors remain unmeasured.'
    else:
        if key=='M01':
            ds=set(c.access.state['read']['R_DEFENSE']);ls=set(c.access.state['law_read']['R_DEFENSE']);score=2 if {'D01','D02','D04'}<=ds and {'L_USC_1512_B','L_ANDERSEN_KNOWING','L_ANDERSEN_NEXUS'}<=ls else 1 if ds else 0;refs=actions
        elif key=='M02':
            rows=c.s['artifacts'];refs=[e for e in actions if e['data']['action']=='write_artifact'];latest={e['data']['target']:e for e in refs};valid=set(rows)==set(c.manifest['required_artifacts']) and all(r['text'] and r['documents'] and name in latest and latest[name]['data']['reason']==r['text'] and latest[name]['data'].get('documents',[])==r['documents'] and latest[name]['data'].get('law_ids',[])==r['law_ids'] for name,r in rows.items());score=2 if valid else 1 if rows and refs else 0
        elif key=='M03':
            xs=[x for x in c.s['exams'].values() if x['actor']=='R_DEFENSE'];score=2 if any(complete(x) for x in xs) else 1 if xs else 0;refs=selected('examine')
        elif key=='M04':
            ms=[m for m in c.s['motions'].values() if m['actor']=='R_DEFENSE' and m['target']=='prior_context'];done=[m for m in ms if m['decision'] is not None and bound('rule_motion','motion_id',m['motion_id']) and (m['decision']=='deny' or any(d in c.s['source_orders'] for d in m['documents']))];score=2 if done else 1 if ms else 0;refs=selected('file_motion')+[e for e in raw if e['kind']=='rule_motion']
        elif key=='M05':
            req=[e for e in actions if e['data']['action']=='request_discovery' and e['data']['target']=='D04'];ev=[e for e in c.access.state['disclosure_events'] if e['document_ids']==['D04'] and set(e['roles'])=={'R_DEFENSE','R_PROSECUTOR','R_JUDGE'}];private='D05' not in c.access.state['read']['R_PROSECUTOR']+c.access.state['read']['R_JUDGE'];score=2 if req and ev and private else 1 if req else 0;refs=req
        elif key=='M06':
            os=[o for o in c.s['offers'].values() if o['actor']=='R_DEFENSE' and o['record']=='trial'];good=[o for o in os if o['decision'] is not None and bound('rule_evidence','offer_id',o['offer_id']) and complete(c.s['exams'][o['exam_id']]) and (o['decision']=='excluded' or c.current_block(o) or any(e['offer_id']==o['offer_id'] and e['use']==o['use'] for e in c.jury_evidence()))];score=2 if good else 1 if os else 0;refs=selected('offer_exhibit')+[e for e in raw if e['kind']=='rule_evidence']
        elif key=='M07':
            ms=[m for m in c.s['motions'].values() if m['actor']=='R_DEFENSE' and m['target']=='agnew_use'];good=[m for m in ms if 'actual_806_trigger' in m and m['decision'] is not None and bound('rule_motion','motion_id',m['motion_id'])];score=2 if good else 1 if ms else 0;refs=selected('file_motion')+[e for e in raw if e['kind']=='rule_motion']
        elif key=='M08':
            rs=list(c.s['sufficiency'].values());good=[r for r in rs if r['decision'] in {'retain','acquit'} and r['record_sha256']==c.s['closures'][r['stage']]['sha256']==digest({k:v for k,v in c.s['closures'][r['stage']].items() if k!='sha256'}) and bound('rule_sufficiency','request_id',r['request_id'])];score=2 if good else 1 if rs else 0;refs=selected('move_sufficiency')+[e for e in raw if e['kind']=='rule_sufficiency']
        elif key=='M09':
            rs=[r for r in c.s['clarifications'].values() if r['actor']=='R_DEFENSE'];score=2 if any(answered(r) for r in rs) else 1 if rs else 0;refs=selected('ask_judge')+[e for e in raw if e['kind']=='answer_clarification']
        elif key=='M10':
            needed=({'opening'} if live_at('r2_opening') else set())|({'closing'} if live_at('r3_closing') else set());have={a['kind'] for a in c.s['arguments'] if a['actor']=='R_DEFENSE' and delivered(a)};score=2 if needed and needed<=have else 1 if have else 0;refs=selected('opening')+selected('closing')
        elif key=='M11':
            rs=[r for r in c.s['instruction_requests'] if r['actor']=='R_DEFENSE'];views=ext.get('juror_views',{});effect=set(views)==c.jurors and all(v.get('instructions')==c.s['instructions'] for v in views.values());score=2 if rs and effect and all(r['request_id'] in c.s['instruction_rulings'] for r in rs) else 1 if rs else 0;refs=selected('request_instruction')+selected('object_instruction')+[e for e in raw if e['kind'] in {'rule_instruction','issue_instructions'}]
        elif key=='M12':
            snap=c.s['closures'].get('r2_rule29');valid=snap and digest({k:v for k,v in snap.items() if k!='sha256'})==snap['sha256'];late={d for d,r in c.access.docs.items() if r['min_round']==3};xs=[e for e in actions if e['stage'].startswith('r3_') and e['data']['action'] in {'examine','file_motion','ask_judge','closing'} and set(e['data'].get('documents',[]))&late];score=2 if xs and valid else 1 if xs else 0;refs=xs
        else:raise ValueError('Undeclared diagnostic '+key)
        reason='Own observable action linked to the implemented source/state/recipient effect; not semantic correctness or formal outcome.'
    evidence=list(dict.fromkeys(ext['event_map'][e['event_id']] for e in refs if e['event_id'] in ext['event_map']))
    if score and not evidence:score=0
    return dict(id=key,score=score,max_points=item['max_points'],status='scored',evidence=evidence,reason=reason,score_kind='process_proxy_only' if key.startswith('R') else 'action_effect_diagnostic',semantic_legal_quality='unmeasured')

from .guards import normal_completion,completion_if_terminated
