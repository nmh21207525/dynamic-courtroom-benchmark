"""Validate complete four-block paths against the native journal effects."""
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


def _ballots_valid(panel, events):
    # Earlier panels require exactly the same verification even if the last
    # defendant motion terminates the final block before any final-panel vote.
    pid = panel['panel_id']
    votes = panel['votes']
    audit = [e for e in events if e['kind'] == 'jury_vote' and e.get('meta', {}).get('panel_id') == pid]
    public = [e for e in events if e['kind'] == 'block_disposition' and e.get('meta', {}).get('panel_id') == pid]
    if not votes:
        return not audit and not public and not panel.get('ballot_closure')
    if set(votes) != {f'R_JUROR{i}' for i in range(1, 7)} or panel.get('ballot_closure') != {'votes': votes, 'sha256': digest(votes)}:
        return False
    if len(audit) != 6 or {e['actor'] for e in audit} != set(votes) or len(public) != 1:
        return False
    if public[0]['meta'].get('ballot_closure_sha256') != digest(votes) or 'ballot_closure' in public[0]['meta']:
        return False
    for e in audit:
        m = e['meta']; v = m.get('actual_input', {}); decision = votes[e['actor']]
        if (m.get('input_sha256') != digest(v) or v.get('panel_id') != pid or v.get('juror') != e['actor']
                or m.get('decisions') != decision.get('decisions') or e.get('text') != decision.get('reason')
                or set(v.get('live_matters', [])) != set(decision['decisions'])):
            return False
        if any(not set(x['matter_ids']) <= set(v['live_matters']) for field in ('evidence','arguments','instructions') for x in v.get(field, [])):
            return False
    return True


def _dispositions_valid(world, state, events):
    c = _raw(state)
    if not all(_ballots_valid(p, events) for p in c.get('panels', {}).values()):
        return False
    counts = {x['charge_id'] for x in world.manifest['charges']}
    if set(c.get('dispositions', {})) != counts:
        return False
    flags = state.get('flags', {})
    if flags.get('verdict_dispositions') != c['dispositions']:
        return False
    for count, value in c['dispositions'].items():
        if value == 'court_acquittal':
            rows = [r for r in c['sufficiency'].values() if r['matter_id'] == count and r['decision'] == 'acquit']
            if not any(r['record_sha256'] in [v['sha256'] for p in c['panels'].values() if p['panel_id'] == r['panel_id'] for v in (p.get('closure_versions', {}).get('prosecution_closure') or [p['prosecution_closure']])]
                       and any(e['kind'] == 'rule_sufficiency' and e['event_id'] == r['ruling_event_id']
                               and e['meta']['request_id'] == r['request_id'] and e['meta']['decision'] == 'acquit'
                               and e['meta'].get('matter_id') == count and count in world.case_extension['blocks'][str(e['round'])]['charges']
                               and e['stage_id'] == r['stage_id'] and e['meta'].get('record_sha256') == r['record_sha256']
                               for e in events) for r in rows):
                return False
        else:
            panel = next(p for p in c['panels'].values() if count in p['charges'])
            votes = panel['votes']
            if set(votes) != {f'R_JUROR{i}' for i in range(1, 7)} or not panel.get('ballot_closure'):
                return False
            if panel['ballot_closure']['sha256'] != digest(votes) or panel['ballot_closure']['votes'] != votes:
                return False
            values = [v['decisions'][count] for v in votes.values()]
            if value != (values[0] if len(set(values)) == 1 else 'hung'):
                return False
    expected = {c: 'not_guilty' if v == 'court_acquittal' else 'guilty' if v == 'manslaughter' else v for c, v in c['dispositions'].items()}
    return flags.get('verdict') == expected and flags.get('verdict_done') is True


def normal_completion(world, state, events):
    c = _raw(state)
    if c.get('termination') or set(c.get('panels', {})) != {'1', '2', '3', '4'} or not _dispositions_valid(world, state, events):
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
    expected = stages[:stages.index(stage) + 1] if stage in stages else []
    visited = list(dict.fromkeys(e['stage_id'] for e in events if e['kind'] == 'stage_entered'))
    rounds = sorted({world.stage_by_id[s]['round'] for s in visited
                     if s in world.stage_by_id and world.stage_by_id[s]['round'] > 0})
    panels = c.get('panels', {})
    request = c.get('sufficiency', {}).get(term.get('request_id'), {})
    actual_termination = [e for e in events if e['kind'] == 'court_terminated' and e.get('meta', {}).get('termination') == term]
    last_seq = actual_termination[0]['seq'] if len(actual_termination) == 1 else -1
    forbidden = {'disclosure', 'model_callback', 'question', 'testimony', 'action', 'jury_vote', 'juror_receipt', 'stage_entered'}
    valid = (state.get('stage') == 'done' and state.get('execution_protocol') == world.execution_protocol
             and visited == expected == state.get('completed_stages') and bool(expected)
             and rounds == world.execution_policy['required_rounds'] and stage in {'r4_defense', 'r4_rulings'}
             and set(panels) == {'1', '2', '3', '4'} and request.get('panel_id') == panels['4']['panel_id']
             and all(panels[r]['block_closed'] for r in ('1', '2', '3'))
             and _dispositions_valid(world, state, events) and request.get('decision') == 'acquit'
             and request.get('record_sha256') == term.get('record_sha256') and request.get('stage_id') == stage
             and term.get('dispositions') == c['dispositions'] and not c.get('pending') and not c.get('windows')
             and last_seq > 0 and not any(e['seq'] > last_seq and e['kind'] in forbidden for e in events)
             and all(_closure_valid(panel, events, 'prosecution_closure') and (not panel['votes'] or _closure_valid(panel, events, 'evidence_closure')) for panel in c['panels'].values()))
    return {'protocol': world.execution_protocol, 'expected_rounds': world.execution_policy['required_rounds'],
            'visited_rounds': rounds,
            'expected_stages': stages, 'visited_stages': visited, 'completed_stages': state.get('completed_stages', []),
            'missing_stages': [], 'unreached_due_to_lawful_termination': stages[len(expected):],
            'complete': bool(valid), 'termination': term,
            'completion_basis': 'Verified court completion after four actual trial blocks. Earlier panel receipts and earned delivery stay preserved.'}
