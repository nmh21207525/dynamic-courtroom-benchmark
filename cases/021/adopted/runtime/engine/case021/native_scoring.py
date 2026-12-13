"""Case-specific script proxies called by the standard grading interfaces."""
import copy
from .court import Court
from .diagnostics import grade


def score_item(item,state,events,world,mock=False):
    ext=state.get('case_extension',{})
    if ext.get('case_id')!='CA-PILOT-021':raise ValueError('missing_registered_case_state')
    head=ext['court_state']['head'];cached=getattr(world,'_nelson_diagnostic_cache',None)
    if cached is None or cached[0]!=head:
        court=Court(world.case);court.s=copy.deepcopy(ext['court_state']);court.access.state=court.s['access']
        rubric=dict(criteria=list(world.case_extension['rubric_extensions'].values()))
        result=grade(court,rubric);rows={r['id']:r for r in result['items']}
        world._nelson_diagnostic_cache=(head,rows)
    else:
        rows=cached[1];court=Court(world.case);court.s=copy.deepcopy(ext['court_state']);court.access.state=court.s['access']
    row=rows[item['id']];evidence=[ext['event_map'][e] for e in row['evidence'] if e in ext['event_map']]
    if row['points'] and item['id'] in {'P07','P08'}:
        kind='opening_submission' if item['id']=='P07' else 'closing_submission'
        keys={r['argument_id'] for r in court.s['arguments'] if r['actor']=='R_DEFENSE' and r['kind']==kind and court.argument_received(r['argument_id']) and r['decision']=='deliver'}
        evidence=[e['event_id'] for e in events if e['kind']=='acknowledge_argument' and e['meta']['result']['argument_id'] in keys]
    if row['points'] and not evidence:
        actions={'P01':'write_artifact','P02':'request_discovery','P03':'examine','P04':'object','P05':'move_sufficiency','P06':'ask_judge','P07':'opening','P08':'closing'}
        evidence=[e['event_id'] for e in events if e['kind']=='action' and e['actor']=='R_DEFENSE' and e['meta'].get('source_action')==actions.get(item['id'])]
    return dict(id=item['id'],score=row['points'],max_points=item['max_points'],status='pending' if row['points'] is None else 'scored',evidence=evidence,
        reason='Observable source-linked action/effect and delivery proxy. The standard independent model-quality anchors remain separate; this does not certify legal correctness.')


from .guards import normal_completion,completion_if_terminated,case_applicable
