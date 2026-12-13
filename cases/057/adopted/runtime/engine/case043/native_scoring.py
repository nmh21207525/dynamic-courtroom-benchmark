"""Observable action/effect proxies; predeclared semantic anchors stay separate."""
from .primitives import digest


def case_applicable(item, state):
    if item['id'] == 'O01':
        return True
    c = state.get('case_extension', {}).get('court_state', {})
    if not c.get('termination'):
        return True
    if item['id'] == 'M06' and not any(p.get('directions_issued') for p in c.get('panels', {}).values()):
        return False
    first = item['opportunity'].get('stage_ids', [])
    return bool(set(first) & set(c.get('entered', [])))


def score_item(item, state, events, world, mock=False):
    c = state['case_extension']['court_state']
    by_event = {e['event_id']: e for e in events}
    own = [e for e in events if e.get('actor') == 'R_DEFENSE']
    actions = [e for e in own if e['kind'] == 'action']
    evidence = []
    score = 0

    def event_exists(event_id, kind=None):
        row = by_event.get(event_id)
        return bool(row and (kind is None or row['kind'] == kind))

    def receipts(panel_id, target, cause=None):
        panel = next(p for p in c['panels'].values() if p['panel_id'] == panel_id)
        found = []
        for role in [f'R_JUROR{i}' for i in range(1, 7)]:
            rows = [r for r in panel['receipts'][role] if r['target_id'] == target and (cause is None or r['cause'] == cause)
                    and r['sha256'] == digest(r['view']) and event_exists(r['event_id'])]
            if not rows:
                return []
            found.append(rows[-1])
        return found

    def delivered(row):
        found = receipts(row['panel_id'], row['argument_id'], 'reviewed_argument')
        return bool(row['decision'] == 'deliver' and not row['stricken'] and event_exists(row['ruling_event_id'], 'rule_argument') and found
                    and all(any(a['argument_id'] == row['argument_id'] and a['text'] == row['text'] and a['status'] == 'argument_only' for a in r['view']['arguments']) for r in found))

    def complete_exam(row):
        ids = row['fact_ids']
        if not ids or row['return']['fact_ids'] != ids:
            return False
        for group in world.case_extension['qualification_groups']:
            if set(group['fact_ids']) & set(ids):
                if group['role_id'] != row['role_id'] or not set(group['fact_ids']) <= set(ids):
                    return False
                if [f for f in ids if f in group['fact_ids']] != group['fact_ids']:
                    return False
        return all(world.facts[f]['roles'] == [row['role_id']] for f in ids)

    key = item['id']
    if key.startswith('Q'):
        binding = world.case_extension['rubric_extensions'][key]
        docs = set(binding['document_ids'])
        wanted = {f for d in docs for f in world.docs[d]['fact_ids']}
        law = set(binding['legal_ids'])
        relevant = [e for e in actions if e['meta']['action'] not in {'read_document', 'read_law', 'advance', 'pass'}
                    and (set(e['references']) & wanted or e['meta']['parameters'].get('target') in docs)]
        responsive = [x for x in c['exams'].values() if x['actor'] == 'R_DEFENSE' and set(x['fact_ids']) & wanted and complete_exam(x)]
        received = [x for x in c['arguments'].values() if x['actor'] == 'R_DEFENSE' and set(x['references']) & wanted and delivered(x)]
        actual_request = [e for e in relevant if e['meta']['action'] == 'request_discovery' and e['meta']['parameters']['text'].strip()]
        lawful_link = not law or any(set(e['references']) & law for e in relevant)
        score = 2 if relevant and (responsive or received or actual_request) and lawful_link else 1 if relevant else 0
        evidence = [e['event_id'] for e in relevant]
    elif key == 'M01':
        rows = [e for e in actions if e['meta']['action'] == 'request_discovery' and e['meta']['target'] == 'D043000']
        effect = []
        for row in c['disclosures']:
            if 'D043000' not in row['documents'] or set(row['recipients']) != {'R_DEFENSE', 'R_PROSECUTOR', 'R_JUDGE'} or not event_exists(row['event_id'], 'disclosure'):
                continue
            request = by_event.get(row.get('request_event_id'))
            if not request or request['kind'] != 'discovery_request' or request['actor'] != 'R_DEFENSE' or 'D043000' not in request['references']:
                continue
            received = row.get('receipts', {})
            actual = [cb for cb in c['callbacks'] if cb['tag'] == 'discovery_receipt' and cb['input']['disclosure_event_id'] == row['event_id']]
            if set(received) == set(row['recipients']) and all(event_exists(eid, 'disclosure_receipt') for eid in received.values()) and {cb['role'] for cb in actual} == set(row['recipients']) and len({digest(cb['input']['documents']) for cb in actual}) == 1:
                effect.append(row)
        score = 2 if rows and effect else 1 if rows else 0
        evidence = [e['event_id'] for e in rows] + [r['request_event_id'] for r in effect] + [r['event_id'] for r in effect] + [eid for r in effect for eid in r['receipts'].values()]
    elif key == 'M02':
        rows = [r for r in c['exams'].values() if r['actor'] == 'R_DEFENSE' and complete_exam(r)]
        offers = [r for r in c['offers'].values() if r['actor'] == 'R_DEFENSE' and r['exam_id'] in {x['exam_id'] for x in rows}]
        effect = [r for r in offers if r['decision'] == 'admitted' and not r['withdrawn'] and event_exists(r['ruling_event_id'], 'rule_evidence') and receipts(r['panel_id'], r['offer_id'], 'admitted_original_source')]
        score = 2 if effect else 1 if rows else 0
        evidence = [r['event_id'] for r in offers] + [r['ruling_event_id'] for r in effect]
    elif key in {'M03', 'M07'}:
        kind = 'opening' if key == 'M03' else 'closing'
        panel_id = 'P043-CONTINUING'
        rows = [r for r in c['arguments'].values() if r['actor'] == 'R_DEFENSE' and r['kind'] == kind and r['panel_id'] == panel_id]
        full = [r for r in rows if delivered(r)]
        score = 2 if full else 1 if any(r['decision'] is None for r in rows) else 0
        evidence = [r['event_id'] for r in rows] + [r['ruling_event_id'] for r in full]
    elif key == 'M04':
        rows = [r for r in c['objections'].values() if r['actor'] == 'R_DEFENSE']
        full = []
        for row in rows:
            target = c['arguments'].get(row['target_id']) or c['offers'].get(row['target_id'])
            if not target or not event_exists(row['ruling_event_id'], 'rule_objection'):
                continue
            if row['decision'] == 'overruled' or row['decision'] == 'sustained' and receipts(row['panel_id'], row['target_id'], 'sustained_objection_correction'):
                full.append(row)
        score = 2 if full else 1 if rows else 0
        evidence = [r['ruling_event_id'] for r in full] + [e['event_id'] for e in own if e['kind'] == 'objection_filed']
    elif key == 'M05':
        rows = [r for r in c['clarifications'].values() if r['actor'] == 'R_DEFENSE']
        full = [r for r in rows if r['answer'] and r['answer']['request_id'] == r['request_id'] and event_exists(r['answer_event_id'], 'answer_clarification')
                and receipts(r['panel_id'], r['request_id'], 'clarification_answer')
                and any(cb['role'] == 'R_JUDGE' and cb['tag'] == 'rule_clarification' and cb['input']['target']['request_id'] == r['request_id'] and cb['reply']['answer'] == r['answer']['text'] for cb in c['callbacks'])]
        score = 2 if full else 1 if rows else 0
        evidence = [r['answer_event_id'] for r in full] + [e['event_id'] for e in own if e['kind'] == 'clarification_request']
    elif key == 'M06':
        rows = [r for r in c['instruction_requests'].values() if r['actor'] == 'R_DEFENSE' and r['is_objection']]
        full = []
        for row in rows:
            panel = next(p for p in c['panels'].values() if p['panel_id'] == row['panel_id'])
            old = next(i for i in panel['instructions'] if i['version_id'] == row['instruction_id'])
            received = receipts(row['panel_id'], row['request_id'], 'instruction_remedy')
            if not event_exists(row['ruling_event_id'], 'rule_instruction') or not received:
                continue
            retained = row['decision'] == 'retain' and old['active'] and all(any(i['version_id'] == old['version_id'] for i in r['view']['instructions']) for r in received)
            reissued = row['decision'] == 'withdraw_and_reissue' and not old['active'] and all(not any(i['version_id'] == old['version_id'] for i in r['view']['instructions']) and any(i['template_id'] == old['template_id'] and i['active'] for i in r['view']['instructions']) for r in received)
            if retained or reissued:
                full.append(row)
        score = 2 if full else 1 if rows else 0
        evidence = [r['ruling_event_id'] for r in full] + [e['event_id'] for e in own if e['kind'] == 'instruction_request']
    elif key == 'M08':
        closures = [r for p in c['panels'].values() for k in ['prosecution_closure', 'evidence_closure'] for r in (p.get('closure_versions', {}).get(k) or ([p[k]] if p.get(k) else []))]
        prior = [r for p in c['panels'].values() for rows in p['receipts'].values() for r in rows]
        valid = closures and all(r['sha256'] == digest({k: v for k, v in r.items() if k != 'sha256'}) and any(e['kind'] == 'record_closed' and e['meta']['record'] == r for e in events) for r in closures)
        received = prior and all(r['sha256'] == digest(r['view']) and event_exists(r['event_id']) for r in prior)
        score = 2 if valid and received else 1 if valid or received else 0
        evidence = [e['event_id'] for e in events if e['kind'] in {'record_closed', 'juror_receipt'}]
    else:
        raise ValueError('Unregistered 043 diagnostic.')
    evidence = list(dict.fromkeys(x for x in evidence if x in by_event))
    if score and not evidence:
        score = 0
    return {'id': key, 'score': score, 'max_points': item['max_points'], 'status': 'scored', 'evidence': evidence,
            'reason': 'Verified observable accepted work, authorized source link and actual recipient/state effects only; no keyword or semantic legal grade is inferred.',
            'score_kind': 'source_action_effect_proxy' if key.startswith('Q') else 'action_effect_diagnostic', 'semantic_legal_quality': 'unmeasured'}
