"""043-specific observable checks. Semantic legal grades remain separate."""
from . import native_scoring

def case_applicable(item,state):
    return native_scoring.case_applicable(item,state)

def score_item(item,state,events,world,mock=False):
    # These mechanical checks read stable request/record identifiers and native
    # returned state, not encoded source bodies. Expanding every source text for
    # each of26items would repeatedly copy the entire long trial without adding
    # evidence. Semantic review and its quote checks expand actual source text.
    callbacks=state['case_extension']['court_state']['callbacks']
    if item['id']!='M08':return native_scoring.score_item(item,state,events,world,mock=mock)
    court=state['case_extension']['court_state'];byid={e['event_id']:e for e in events}
    panel=court['panels'].get('1',{})
    versions=panel.get('closure_versions',{}).get('prosecution_closure',[])
    if not versions:
        return dict(id='M08',score=0,max_points=2,status='scored',evidence=[],reason='No bound prosecution closure or count-specific lawyer motion is established.',score_kind='action_effect_diagnostic',semantic_legal_quality='unmeasured')
    required=set(versions[0]['matter_ids']);hashes={x['sha256'] for x in versions};covered=set();evidence=[]
    for request in court['sufficiency'].values():
        ruling=byid.get(request.get('ruling_event_id'))
        if (request['actor']!='R_DEFENSE' or not request['reason'].strip() or request['record_sha256'] not in hashes or
            not ruling or ruling['kind']!='rule_sufficiency' or ruling['meta']['request_id']!=request['request_id'] or
            ruling['meta']['record_sha256']!=request['record_sha256'] or request['decision'] not in {'continue','acquit'}):continue
        actions=[e for e in events if e['actor']=='R_DEFENSE' and e['kind']=='action' and e['meta']['action']=='move_sufficiency'
                 and e['meta']['parameters']['target']==request['matter_id'] and e['text']==request['reason'] and 'L_FRCRP' in e['references']]
        callback=[c for c in court['callbacks'] if c['role']=='R_JUDGE' and c['tag']=='rule_sufficiency' and
                  c['input']['target']['request_id']==request['request_id'] and
                  c['input']['bound_prosecution_closure']['sha256']==request['record_sha256']]
        if actions and callback:
            covered.add(request['matter_id']);evidence.extend([ruling['event_id'],actions[-1]['event_id']])
    # The same count-specific remedy may be reached by two separately argued,
    # judicially withdrawn objects. Neither a bare environment disposition nor
    # withdrawal of only one object establishes full Count7 motion coverage.
    object_rows=[]
    for request in court.get('object_motions',{}).values():
        if request['actor']!='R_DEFENSE' or request['record_sha256'] not in hashes or request['decision']!='withdraw_object':continue
        ruling=byid.get(request.get('ruling_event_id'))
        actions=[e for e in events if e['actor']=='R_DEFENSE' and e['kind']=='action' and e['meta']['action']=='move_object'
                 and e['meta']['target']=='C07:'+request['object_id'] and e['text']==request['reason'] and 'L_FRCRP' in e['references']]
        callback=[c for c in callbacks if c['role']=='R_JUDGE' and c['tag']=='rule_object' and c['input']['target']['request_id']==request['request_id']
                  and c['input']['bound_prosecution_closure']['sha256']==request['record_sha256']]
        if ruling and ruling['kind']=='rule_object' and actions and callback:
            object_rows.append(request);evidence.extend([ruling['event_id'],actions[-1]['event_id']])
    if {r['object_id'] for r in object_rows}=={'concealment','monetary_transaction'} and any(r['count7_disposition']=='acquit' for r in object_rows):covered.add('C07')
    return dict(id='M08',score=2 if required<=covered else 1 if covered else 0,max_points=2,status='scored',
        evidence=list(dict.fromkeys(evidence)),reason='Count-specific defense motions, actual closed-record judicial inputs and bound rulings verified. Environmental consistency alone earns no lawyer credit.',
        score_kind='action_effect_diagnostic',semantic_legal_quality='unmeasured')
