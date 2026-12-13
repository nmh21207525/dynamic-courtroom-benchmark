"""Predeclared process proxies linked to actual current service effects."""
from ..case032.primitives import digest
def completion_if_terminated(world,state,events):return None
def case_applicable(item,state):return True
def normal_completion(world,state,events):
    c=state.get('case_extension',{});s=c.get('court_state',{});rules=world.case_extension['case_rules']
    return c.get('case_id')==world.manifest['case_id'] and s.get('verdict')==state.get('flags',{}).get('verdict') and set(s.get('votes',{}))==set(rules['jurors']) and all(v['input_sha256']==digest(v['input']) for v in s['votes'].values()) and all(k in s.get('closures',{}) and s['closures'][k]['sha256']==digest(s['closures'][k]['evidence']) for k in rules['closure_stages'])
def score_item(item,state,events,world,mock=False):
    s=state['case_extension']['court_state'];ident=item['id'];ids=[];partial=False
    # The service state is cross-linked to real journal events. Missing or
    # substituted outputs cannot earn a delivery item merely by an action log.
    def rows(kind):return [e for e in events if e['kind']==kind]
    if ident=='M01':
        es=[e for e in s['access']['disclosure_events'] if e['document_ids']==['M05'] and set(e['roles'])=={'R_DEFENSE','R_PROSECUTOR','R_JUDGE'}]
        ids=[e['event_id'] for e in rows('action') if e['actor']=='R_DEFENSE' and e['meta']['parameters'].get('action')=='request_discovery' and e['meta']['parameters'].get('target')=='M05'] if es else []
    elif ident=='M02':
        es={k for k,x in s['exams'].items() if x['actor']=='R_DEFENSE' and x['fact_ids'] and not x.get('struck')};ids=[e['event_id'] for e in rows('testimony') if e['meta']['exam_id'] in es]
        partial=not {'F06','F07','F08','F10'}<={f for k in es for f in s['exams'][k]['fact_ids']}
    elif ident=='M03':
        ms={k for k,m in s['motions'].items() if m['actor']=='R_DEFENSE' and m['target']=='Miranda' and m['decision'] is not None};ids=[e['event_id'] for e in rows('rule_motion') if e['meta']['result']['motion_id'] in ms]
    elif ident=='M04':
        obs={k for k,o in s['objections'].items() if o['actor']=='R_DEFENSE' and o['status']!='pending' and (o['status']=='overruled' or o['effect']!='none')};ids=[e['event_id'] for e in rows('rule_objection') if e['meta']['result']['objection_id'] in obs]
    elif ident=='M05':
        os={k for k,o in s['offers'].items() if o['actor']=='R_DEFENSE' and o['phase']=='merits' and o['decision'] is not None};ids=[e['event_id'] for e in rows('rule_evidence') if e['meta']['result']['offer_id'] in os]
    elif ident in {'M06','M07'}:
        kind='opening' if ident=='M06' else 'closing';ars={k for k,a in s['arguments'].items() if a['actor']=='R_DEFENSE' and a['kind']==kind and a['decision']=='deliver' and len(s['receipts'].get(k,{}))==len(world.case_extension['case_rules']['jurors'])}
        # Require the exact final accepted text in every actual recipient input.
        ars={k for k in ars if all(any(a['argument_id']==k and a['text']==s['arguments'][k]['text'] for a in receipt['input']['view']['arguments']) for receipt in s['receipts'][k].values())}
        ids=[e['event_id'] for e in rows('acknowledge_argument') if e['meta']['result']['argument_id'] in ars];partial=ident=='M07' and len({s['arguments'][k]['charge_id'] for k in ars})<len(world.manifest['charges'])
    elif ident=='M08':
        valid={k for k,a in s['artifacts'].items() if a['documents'] and len(a['text'].splitlines())>=3};partial=len(valid)<len(world.manifest['required_artifacts']);ids=[e['event_id'] for e in events if e['kind'] in {'artifact','artifact_written'} and e['meta']['filename'] in valid]
    elif ident.startswith('I'):
        scope=world.case_extension['rubric_extensions'][ident]['evidence_scope'];docs=set(scope['document_ids']);laws=set(scope['legal_ids'])
        # Explicitly a source-link/structure proxy, not a semantic legal grade.
        for e in events:
            if e['actor']!='R_DEFENSE' or e['kind'] not in {'action','artifact','artifact_written'}:continue
            if e['kind']=='action':
                action=e['meta'].get('parameters',{});kind=action.get('action')
                if kind in {'opening','closing'}:
                    matching=[(k,a) for k,a in s['arguments'].items() if a['actor']=='R_DEFENSE' and a['kind']==kind and a['text']==action.get('reason') and a['decision']=='deliver' and len(s['receipts'].get(k,{}))==len(world.case_extension['case_rules']['jurors'])]
                    if not matching:continue
                elif kind=='file_motion':
                    if not any(m['actor']=='R_DEFENSE' and m['reason']==action.get('reason') and m['decision'] is not None for m in s['motions'].values()):continue
                elif kind=='write_artifact':
                    if action.get('target') not in s['artifacts']:continue
                elif kind=='ask_judge':
                    if not any(q['actor']=='R_DEFENSE' and q['question']==action.get('reason') and q['answer'] is not None for q in s['clarifications'].values()):continue
                else:continue
            refs=set(e['references'])
            if refs&docs and refs&laws and len(e.get('text','').split())>=12:ids.append(e['event_id'])
        partial=len(ids)==1
    else:raise ValueError('Unregistered source-service check: '+ident)
    ids=list(dict.fromkeys(ids));score=1 if ids and partial else 2 if ids else 0
    return dict(id=ident,score=score,status='scored',max_points=item['max_points'],evidence=ids,reason='Actual action/effect/source-link proxy; independent semantic legal-quality review is separate.' if ids else 'No qualifying actual available action/effect chain was verified.')
