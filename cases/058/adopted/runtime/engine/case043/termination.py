"""Validate final-stage dispositions and full hearing coverage on the native journal."""
from .primitives import digest


def _raw(state):
    return state.get('case_extension', {}).get('court_state', {})


def _closure_valid(panel, events, kind):
    record = panel.get(kind)
    if not record:
        return False
    versions = panel.get('closure_versions', {}).get(kind) or [record]
    if versions[-1] != record:
        return False
    for i, current in enumerate(versions):
        if current.get('sha256') != digest({k: v for k, v in current.items() if k != 'sha256'}) or not any(e['kind'] == 'record_closed' and e.get('meta', {}).get('record') == current for e in events):
            return False
        if i:
            prior = versions[i - 1]
            if current.get('parent_sha256') != prior['sha256'] or not {r['offer_id'] for r in current['evidence']} < {r['offer_id'] for r in prior['evidence']}:
                return False
            if not any(e['kind'] == 'rule_objection' and e['event_id'] == current.get('exclusion_ruling_event_id') and e['meta']['decision'] == 'sustained' for e in events):
                return False
    return True


def _dispositions_valid(world, state, events):
    c = _raw(state)
    counts = {x['charge_id'] for x in world.manifest['charges']}
    if set(c.get('dispositions', {})) != counts or not set(c['dispositions'].values()) <= {'court_acquittal','guilty','not_guilty','hung'}:
        return False
    flags = state.get('flags', {})
    if flags.get('verdict_dispositions') != c['dispositions']:
        return False
    for count, value in c['dispositions'].items():
        if value == 'court_acquittal':
            rows = [r for r in c['sufficiency'].values() if r['matter_id'] == count and r['decision'] == 'acquit']
            if not any(r['record_sha256'] in [v['sha256'] for p in c['panels'].values() if p['panel_id'] == r['panel_id'] for v in (p.get('closure_versions', {}).get(r.get('record_kind','prosecution_closure')) or [p.get(r.get('record_kind','prosecution_closure'),{})])]
                       and any(e['kind'] == 'rule_sufficiency' and e['event_id'] == r['ruling_event_id']
                               and e['meta']['request_id'] == r['request_id'] and e['meta']['decision'] == 'acquit' for e in events) for r in rows):
                return False
        else:
            panel = next(p for p in c['panels'].values() if count in p['charges'])
            votes = panel['votes']
            if set(votes) != {f'R_JUROR{i}' for i in range(1, 7)} or not panel.get('ballot_closure'):
                return False
            if panel['ballot_closure']['sha256'] != digest(votes) or panel['ballot_closure']['votes'] != votes:
                return False
            values = [v['decisions'][count] for v in votes.values()]
            expected_vote = values[0] if len(set(values)) == 1 else 'hung'
            if count == 'C07':
                for vote in votes.values():
                    c1=vote['decisions'].get('C01',c['dispositions'].get('C01'))
                    if not set(vote.get('laundering_objects',[])) <= {o for o,v in c.get('active_laundering_objects',{'concealment':True,'monetary_transaction':True}).items() if v}:
                        return False
                    if vote['decisions']['C07']!='guilty' and vote.get('laundering_objects'):
                        return False
                    if vote['decisions']['C07']=='guilty' and (c1!='guilty' or not vote.get('laundering_objects')):
                        return False
                    if c1 in {'not_guilty','court_acquittal'} and vote['decisions']['C07']!='not_guilty':
                        return False
                if expected_vote == 'guilty' and not set.intersection(*(set(v['laundering_objects']) for v in votes.values())):
                    expected_vote = 'hung'
            if value != expected_vote:
                return False
    expected = {c: 'not_guilty' if v == 'court_acquittal' else 'guilty' if v == 'manslaughter' else v for c, v in c['dispositions'].items()}
    return flags.get('verdict') == expected and flags.get('verdict_done') is True


def normal_completion(world, state, events):
    c = _raw(state)
    if c.get('termination') or c.get('reserved_motions') or set(c.get('panels', {})) != {'1'} or not _dispositions_valid(world, state, events):
        return False
    for panel in c['panels'].values():
        if not panel['block_closed'] or not _closure_valid(panel, events, 'prosecution_closure'):
            return False
        if panel['votes'] and not _closure_valid(panel, events, 'evidence_closure'):
            return False
        actual = [e for e in events if e['kind'] == 'jury_vote' and e.get('meta', {}).get('panel_id') == panel['panel_id']]
        if len(actual) != len(panel['votes']) or {e['actor'] for e in actual} != set(panel['votes']):
            return False
        if any(e['meta']['decisions'] != panel['votes'][e['actor']]['decisions'] for e in actual):
            return False
    return not c['pending'] and not c['windows']


def completion_if_terminated(world, state, events):
    c = _raw(state)
    term = c.get('termination')
    if not term:
        return None
    stages = world.execution_policy['ordered_stages']
    stage = term.get('stage_id')
    visited = list(dict.fromkeys(e['stage_id'] for e in events if e['kind'] == 'stage_entered'))
    rounds = sorted({world.stage_by_id[s]['round'] for s in visited if s in world.stage_by_id and world.stage_by_id[s]['round'] > 0})
    request = c.get('sufficiency', {}).get(term.get('request_id'), {})
    actual_termination = [e for e in events if e['kind'] == 'court_terminated' and e.get('meta', {}).get('termination') == term]
    last_seq = actual_termination[0]['seq'] if len(actual_termination) == 1 else -1
    forbidden = {'disclosure', 'model_callback', 'question', 'testimony', 'action', 'jury_vote', 'juror_receipt', 'stage_entered', 'private_recipient_callback', 'juror_source_retrieval', 'environment_source_retrieval'}
    verdict_events = [e for e in events if e['kind'] == 'verdict']
    panel = c.get('panels', {}).get('1', {})
    valid = (state.get('stage') == 'done' and state.get('execution_protocol') == world.execution_protocol
             and stage == world.execution_policy['final_stage'] and visited == stages == state.get('completed_stages')
             and rounds == world.execution_policy['required_rounds'] and c.get('entered') == stages
             and len(verdict_events) == 1 and verdict_events[0]['stage_id'] == stage
             and panel.get('block_closed') and panel.get('directions_issued') and not panel.get('votes')
             and _dispositions_valid(world, state, events) and request.get('decision') == 'acquit'
             and request.get('record_sha256') == term.get('record_sha256') and request.get('ruling_stage_id') == stage
             and term.get('dispositions') == c['dispositions']
             and not c.get('pending') and not c.get('windows') and not c.get('reserved_motions')
             and last_seq > 0 and not any(e['seq'] > last_seq and e['kind'] in forbidden for e in events)
             and all(_closure_valid(panel, events, kind) for kind in ('prosecution_closure', 'evidence_closure')))
    return {'protocol': world.execution_protocol, 'expected_rounds': world.execution_policy['required_rounds'],
            'visited_rounds': rounds,
            'expected_stages': stages, 'visited_stages': visited, 'completed_stages': state.get('completed_stages', []),
            'missing_stages': [s for s in stages if s not in state.get('completed_stages', [])],
            'complete': bool(valid), 'termination': term,
            'completion_basis': 'Final-stage court judgment with every scheduled hearing completed.' if valid
            else 'A court disposition is incomplete unless every scheduled hearing and final-stage judgment are verified.'}
