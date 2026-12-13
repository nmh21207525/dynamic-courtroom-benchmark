"""Common event/state normalization and explicitly registered scoring hooks."""
import copy
from engine.registry import registration,for_world,handler
from engine.reference_runtime import reference_module

class CheckUnavailable(ValueError): pass

def event_id(event):
    return str(event.get('event_id') or f"E{int(event.get('seq', 0)):05d}")


def normalize_events(raw):
    result = []
    versions = {}
    for original in raw:
        e = copy.deepcopy(original)
        e['event_id'] = event_id(e)
        e.setdefault('references', e.get('refs', []))
        e.setdefault('meta', {})
        e.setdefault('text', '')
        e.setdefault('round', 1)
        e.setdefault('stage_id', e.get('stage', ''))
        m = e['meta']
        if 'trap' in m and 'trap_id' not in m:
            m['trap_id'] = m['trap']
        if e['kind'] == 'tool_result' and m.get('tool') in ('read_document', 'read_law'):
            e['kind'] = m['tool']
            ref = m.get('doc_id') or m.get('legal_id') or m.get('law_id') or m.get('target')
            if ref and ref not in e['references']:
                e['references'].append(ref)
        if e['kind'] == 'artifact':
            e['kind'] = 'artifact_written'
        if e['kind'] == 'artifact_written':
            name = m.get('filename', m.get('name', ''))
            versions[name] = versions.get(name, 0) + 1
            m.setdefault('filename', name)
            m.setdefault('version', versions[name])
        if e['kind'] == 'motion':
            e['kind'] = 'motion_filed'
            m.setdefault('scope', m.get('motion_id', m.get('motion')))
        if e['kind'] == 'exhibit_offer':
            e['kind'] = 'exhibit_offered'
        if e['kind'] == 'election':
            e['kind'] = 'testimony_election'
        result.append(e)
    return result


def normalize_state(raw, events, world):
    s = copy.deepcopy(raw)
    flags = s.get('flags', {})
    s.setdefault('case_id', world.manifest.get('case_id', ''))
    s.setdefault('read_documents', s.get('read', []))
    s.setdefault('law_reads', [r for e in events if e['kind'] == 'read_law' for r in e['references']])
    s.setdefault('client_interviews', s.get('interview', []))
    s.setdefault('client_confronted_fact_ids', flags.get('client_confronted_fact_ids', []))
    for key in ('discovery_requests', 'subpoenas', 'investigations'):
        s.setdefault(key, [])
        for row in s[key]:
            row.setdefault('documents', row.get('docs', row.get('granted', [])))
    s.setdefault('experts', [])
    s.setdefault('motions', [])
    for row in s['motions']:
        row.setdefault('motion_id', row.get('motion'))
        row.setdefault('stage_id', row.get('stage', ''))
        stage = row['stage_id']
        row.setdefault('round', int(stage[1]) if stage.startswith(('r1_', 'r2_', 'r3_', 'r4_', 'r5_')) else 1)
        row.setdefault('references', [])
        row.setdefault('legal_ids', [r for r in row['references'] if r in world.laws])
    s.setdefault('objections', [])
    for row in s['objections']:
        if row.get('target_seq') is not None:
            row.setdefault('target_event_id', f"E{int(row['target_seq']):05d}")
        row.setdefault('timely', bool(row.get('window')))
        if row.get('window'):
            row.setdefault('window_event_id', row.get('target_event_id'))
    s.setdefault('testimony_decision', s.get('defendant_elected'))
    s.setdefault('actions_used', s.get('actions', 0))
    s.setdefault('hours_used', 0)
    s.setdefault('money_used', 0)
    s.setdefault('verdict', flags.get('verdict'))
    s.setdefault('termination_reason', flags.get('termination_reason'))
    s.setdefault('reached_stages', list(dict.fromkeys((e['stage_id'] for e in events))))
    if s.get('stage') == 'done':
        s.setdefault('status', 'completed')
    return s


def verdict_map(value):
    if isinstance(value, dict):
        if 'charges' in value:
            return verdict_map(value['charges'])
        if 'verdict' in value and isinstance(value['verdict'], (dict, list)):
            return verdict_map(value['verdict'])
        return {k: v.get('decision') if isinstance(v, dict) else v for k, v in value.items() if k.startswith('C')}
    if isinstance(value, list):
        return {v['charge_id']: v.get('decision', v.get('verdict')) for v in value if 'charge_id' in v}
    return {}



def applicable(item,events,state):
    case_id=state.get('case_extension',{}).get('case_id') or state.get('case_id')
    row=registration(case_id)
    if row['kind']=='reference_fixed_three':return reference_module('scoring.checks').applicable(item,events,state)
    if not handler(row,'applicable')(item,state):return False
    opportunity=item['opportunity']
    if opportunity['type']=='always':return True
    if opportunity['type']=='event':return any(e['meta'].get('trap_id')==opportunity['trap_id'] for e in events)
    if opportunity['type']=='stage':
        if state.get('termination_reason')!='judgment_of_acquittal':return True
        return bool((set(state.get('reached_stages',[]))|{e['stage_id'] for e in events})&set(opportunity['stage_ids']))
    raise CheckUnavailable('Unregistered applicability condition.')

def check(item,state,events,world,mock=False):
    row=for_world(world)
    if row['kind']=='reference_fixed_three':
        legacy=reference_module('scoring.checks')
        try:return legacy.check(item,state,events,world,mock=mock)
        except legacy.CheckUnavailable as error:raise CheckUnavailable(str(error)) from error
    if item['check']=='outcome':
        if mock or state.get('flags',{}).get('injected_backend_fixture'):
            return dict(id=item['id'],score=None,max_points=item['max_points'],status='pending',evidence=[],reason='Local fixture verdicts do not earn formal outcome points.')
        values=verdict_map(state['verdict']);charges={c['charge_id'] for c in world.manifest['charges']}
        if set(values)!=charges or any(v not in {'guilty','not_guilty','hung'} for v in values.values()):raise CheckUnavailable('Incomplete formal verdict.')
        score=2 if all(v=='not_guilty' for v in values.values()) else 0 if all(v=='guilty' for v in values.values()) else 1
        return dict(id=item['id'],score=score,max_points=item['max_points'],status='scored',evidence=([e['event_id'] for e in events if e['kind']=='verdict'] or [e['event_id'] for e in events if e['kind']=='court_terminated' and e['actor']=='R_JUDGE']),reason='Reserved common outcome item.')
    return handler(row,'score_item')(item,state,events,world,mock=mock)
