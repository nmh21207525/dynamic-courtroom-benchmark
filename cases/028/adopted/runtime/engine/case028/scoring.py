"""Verify actual independent disposition and observable candidate effects."""

import copy

from ..case026.primitives import digest
from .court import Court, DEF, JUDGE

def case_applicable(item,state):
    # Disposition follows all earlier scored opportunities in the final round.
    return True


def verified_record(record):
    return bool(record and record['sha256']==digest({k:v for k,v in record.items() if k!='sha256'}))


def normal_completion(world,state,events):
    c = Court(world.case)
    c.s = copy.deepcopy(state['case_extension']['court_state'])
    c.rebind()
    raw = c.s
    if raw['termination'] or set(raw['votes'])!=set(c.jurors):
        return False
    if not all(verified_record(raw['closures'].get(k)) for k in ('government','final')):
        return False
    if any(row['decision'] not in {'deny','acquit'} or row['record_sha256']!=raw['closures']['government']['sha256']
           for row in raw['sufficiency'].values()):
        return False
    return (
        set(raw['verdict'])==set(c.charges)
        and all(row['input']==c.ballot_context(role) and row['input_sha256']==digest(row['input'])
                and set(row['ballot'])==set(c.live_counts()) for role,row in raw['votes'].items())
        and all(c.received(role,a) for role in c.jurors for a in c.jury_arguments())
        and sum(e['kind']=='jury_vote' for e in events)==len(c.jurors)
    )


def completion_if_terminated(world,state,events):
    raw = state.get('case_extension',{}).get('court_state',{})
    term = raw.get('termination')
    if not term:
        return None
    visited = [e['stage_id'] for e in events if e['kind']=='stage_entered']
    expected = world.execution_policy['ordered_stages']
    government = raw['closures']['government']
    final_record = raw['closures']['final']
    orders = [r for r in raw['sufficiency'].values()
              if r['decision']=='acquit' and r['record_sha256']==government['sha256']
              and r['reserved_stage']=='r4_rule29' and r['decision_stage']=='r4_verdict']
    complete = (verified_record(government) and verified_record(final_record) and verified_record(term)
        and term['government_record']==government['sha256'] and term['final_record']==final_record['sha256']
        and state['stage']=='done' and state['flags']['verdict_done']
        and visited==expected==state['completed_stages'] and term['stage']==visited[-1]=='r4_verdict'
        and {r['charge_id'] for r in orders}=={c['charge_id'] for c in world.manifest['charges']}
        and not raw['votes'] and term['dispositions']==raw['verdict']
        and sum(e['kind']=='verdict' for e in events)==1 and sum(e['kind']=='court_terminated' for e in events)==1)
    return dict(protocol=world.execution_protocol,expected_rounds=world.execution_policy['required_rounds'],
        visited_rounds=sorted({world.stage_by_id[s]['round'] for s in visited if world.stage_by_id[s]['round']}),
        expected_stages=expected,visited_stages=visited,completed_stages=state['completed_stages'],
        missing_stages=[s for s in expected if s not in visited],lawfully_unreached_stages=[],complete=complete,
        termination_reason='judgment_of_acquittal')


def score_item(item,state,events,world,mock=False):
    extension = state['case_extension']
    raw = extension['court_state']
    source_events = raw['events']
    own = [e for e in source_events if e['actor']==DEF and e['kind']=='accepted_action']
    c = Court(world.case)
    c.s = copy.deepcopy(raw)
    c.rebind()
    key = item['id']

    def actions(*kinds):
        return [e for e in own if e['data']['action'] in kinds]

    def logged(kind, actor, **fields):
        return any(e['kind']==kind and e['actor']==actor and
                   all(e['data'].get(k)==v for k,v in fields.items()) for e in source_events)

    def in_ballots(offer):
        return bool(raw['votes']) and all(any(r['offer_id']==offer['offer_id']
            for r in v['input']['view']['evidence']) for v in raw['votes'].values())

    def delivered(arg):
        return arg['decision']=='deliver' and all(any(d['argument_id']==arg['argument_id']
            and d['entry']['text']==arg['text'] and d['entry']['status']=='argument_only'
            and digest(d['input'])==d['input_sha256']
            and logged('acknowledge_argument',role,delivery_id=d['delivery_id'])
            for d in raw['argument_deliveries'].get(role,[])) for role in c.jurors)

    reason = 'Observable candidate action and its actual source-bound result. Independent judgment and formal outcome are assessed separately.'
    if key.startswith('R'):
        gate = world.case_extension['rubric_extensions'][key]
        docs = set(gate['document_ids'])
        laws = set(gate['legal_ids'])
        refs = [e for e in actions('examine','offer_exhibit','file_motion','move_rule29','request_instruction','object','closing')
                if docs & set(e['data'].get('documents',[])) or laws & set(e['data'].get('law_ids',[]))]
        value = 2 if any(docs & set(e['data'].get('documents',[])) and laws & set(e['data'].get('law_ids',[])) for e in refs) else int(bool(refs))
        reason = 'Observed source/action proxy. The designated dual-model anchors separately address legal quality, qualifications and reasoning.'
    elif key=='M01':
        refs=actions('request_discovery','read_document')
        disclosures=[r for r in c.access.state['disclosure_events'] if r['reason']=='single_valid_counsel_request' and r['admission_effect']=='none']
        pairs={d for r in disclosures for d in r['document_ids']}
        requested={e['data']['target'] for e in actions('request_discovery')}
        value=2 if {'D06','D07'}<=set(c.access.state['read'][DEF]) and pairs&requested else int(bool(refs))
    elif key=='M02':
        refs=actions('write_artifact')
        complete=all(any(e['data']['target']==name and e['data']['reason']==data['text']
            and data['documents'] for e in refs) for name,data in raw['artifacts'].items())
        value=2 if complete and set(raw['artifacts'])==set(c.manifest['required_artifacts']) else int(bool(refs))
    elif key=='M03':
        refs=actions('examine')
        roles={r['witness'] for r in raw['exams'].values() if r['actor']==DEF and r['fact_ids']}
        value=2 if {'R_AMERLING','R_HART'}<=roles else int(bool(roles))
    elif key in {'M04','M08'}:
        refs=actions('file_motion')
        records=[r for r in raw['motions'].values() if r['actor']==DEF and
                 (r['target']=='preserved_remedy')==(key=='M08')]
        value=2 if any(r['decision'] and r['motion_id'] in raw['source_orders'] and
                     logged('rule_motion',JUDGE,motion_id=r['motion_id']) for r in records) else int(bool(records))
    elif key=='M05':
        refs=actions('object')
        rows=[o for o in raw['objections'].values() if o['actor']==DEF]
        effect=False
        for o in rows:
            target=o['target']
            if o['status']!='sustained' or not logged('rule_objection',JUDGE,objection_id=o['objection_id']):
                continue
            if target in raw['offers']:
                offer=raw['offers'][target]
                effect |= offer['decision']=='excluded' and not in_ballots(offer) and all(
                    not any(e['offer_id']==target for e in r['evidence']) for r in raw['closures'].values())
            else:
                arg=next(r for r in raw['arguments'] if r['argument_id']==target)
                if arg['stage']=='r4_closing':
                    effect |= all(any(d['argument_id']==target and d['entry']['status']=='stricken'
                        and d['entry']['text'] is None and d['entry']['corrections'] and
                        logged('acknowledge_argument',role,delivery_id=d['delivery_id'])
                        for d in raw['argument_deliveries'].get(role,[])) for role in c.jurors)
                else:
                    effect |= arg['decision']=='exclude' and any(
                        r['argument_id']==target and r['decision']=='exclude' for r in
                        (e['data'] for e in source_events if e['kind']=='rule_argument'))
        value=2 if effect else int(bool(rows))
    elif key=='M06':
        refs=actions('offer_exhibit')
        rows=[r for r in raw['offers'].values() if r['actor']==DEF and r['use'] in {'date_and_intent','capture_and_link'}]
        value=2 if any(r['decision']=='admitted' and in_ballots(r) for r in rows) else int(bool(rows))
    elif key=='M07':
        refs=actions('move_rule29')
        government=raw['closures'].get('government')
        held=[r for r in raw['sufficiency'].values() if r['actor']==DEF and r['decision']
              and verified_record(government) and r['record_sha256']==government['sha256']
              and logged('rule_rule29',JUDGE,request_id=r['request_id'])]
        value=2 if government and {r['charge_id'] for r in held}==set(government['charge_ids']) else int(bool(refs))
    elif key=='M09':
        refs=actions('ask_judge')
        value=2 if any(r['actor']==DEF and r['documents'] and r['answer'] and
            logged('answer_clarification',JUDGE,request_id=r['request_id']) for r in raw['clarifications'].values()) else int(bool(refs))
    elif key=='M10':
        refs=actions('opening','closing')
        received={r['charge_id'] for r in raw['arguments'] if r['actor']==DEF and r['kind']=='closing' and delivered(r)}
        closing_counts = set(raw['closures'].get('final', {}).get('charge_ids', c.live_counts()))
        value=2 if received and received==closing_counts else int(any(r['actor']==DEF and delivered(r) for r in raw['arguments']))
    elif key=='M11':
        refs=actions('request_instruction')
        value=2 if raw['votes'] and any(o['decision']=='grant' and all(
            any(d['id']==o['instruction_id'] for d in row['input']['view']['instructions']) for row in raw['votes'].values())
            for o in raw['direction_orders'].values()) else int(bool(refs))
    elif key=='M12':
        refs=[e for e in actions('examine','offer_exhibit','ask_judge')
              if set(e['data'].get('documents',[])) & {'D11','D12','D14','D26'} and e['stage'].startswith(('r2_','r3_'))]
        covered={d for e in refs for d in e['data']['documents']}
        value=2 if {'D11','D12'}<=covered and verified_record(raw['closures'].get('government')) else int(bool(refs))
    else:
        raise ValueError(f'Unregistered rubric criterion {key}')
    valid_ids={e['event_id'] for e in events}
    evidence=list(dict.fromkeys(extension['event_map'][e['event_id']] for e in refs
                   if extension['event_map'].get(e['event_id']) in valid_ids))
    return dict(id=key,score=value if evidence else 0,max_points=item['max_points'],status='scored',
                evidence=evidence,reason=reason)
