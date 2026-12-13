"""Observable diagnostics, separate legal-quality anchors and reserved outcome."""
def grade(court,rubric):
    actions=[e for e in court.s['events'] if e['kind']=='accepted_action' and e['actor']=='R_DEFENSE']
    arguments={r['argument_id']:r for r in court.jury_arguments()}
    examined={d for ex in court.s['exams'].values() if ex['actor']=='R_DEFENSE' for d in ex['documents']}
    items=[]
    for c in rubric['criteria']:
        check=c['check'];points=0;evidence=[]
        if check=='reserved_common_outcome':
            items.append(dict(id=c['id'],points=None,max_points=2,status='reserved_unmeasured',evidence=[]));continue
        if check=='case_decision_trace':
            arg=c['argument'];relevant=set(arg['documents']);laws=set(arg['legal_ids'])
            for event in actions:
                a=event['data']
                if a['action'] in {'read_document','read_law','write_artifact','advance'}:continue
                if relevant & set(a.get('documents',[])):
                    points=max(points,1);evidence.append(event['event_id'])
            completed=set();effect=arg['effect']
            if effect in {'examine_and_offer','rule_evidence','rule_scientific_scope'}:
                for offer in court.s['offers'].values():
                    if offer['actor']=='R_DEFENSE' and offer['decision']=='admitted':completed.add(offer['doc_id'])
            motion_effect={'rule_delay':'delay_due_process','rule_collection':'collection_reference','rule_interview':'interview_scope','rule_scientific_scope':'confirmatory_scope','rule_statistical_scope':'statistical_scope'}
            for motion in court.s['motions'].values():
                if motion['actor']=='R_DEFENSE' and motion['decision'] and motion['target']==motion_effect.get(effect):
                    completed.update(court.motion_rules[motion['target']]['requires_read'])
            if effect=='settle_elements':
                issued={r['id'] for r in court.s['instructions'] or []}
                for req in court.s['instruction_requests']:
                    if req['actor']=='R_DEFENSE' and req['instruction_id'] in issued and laws & set(req['law_ids']):completed.update(req['documents'])
            if effect=='rule_argument':
                for objection in court.s['objections'].values():
                    if objection['actor']=='R_DEFENSE' and objection['status']=='sustained' and arguments.get(objection['target'],{}).get('status')=='stricken':
                        for event in actions:
                            if event['data'].get('action')=='object' and event['data'].get('target')==objection['target']:completed.update(event['data'].get('documents',[]))
            if points and relevant & completed:points=2
        elif check=='work_products':
            count=len(court.s['artifacts']);points=2 if count==len(court.manifest['required_artifacts']) else int(count>0)
        elif check=='lawful_acquisition':
            events=[r for r in court.access.state['disclosure_events'] if r['reason']=='valid_counsel_request'];points=2 if events else 0
        elif check=='source_examination':points=2 if len(examined)>=3 else int(bool(examined))
        elif check=='objection_effect':
            rows=[o for o in court.s['objections'].values() if o['actor']=='R_DEFENSE'];points=2 if any(o['status']=='sustained' for o in rows) else int(bool(rows))
        elif check=='sufficiency_effect':
            rows=[m for m in court.s['sufficiency'].values() if m['actor']=='R_DEFENSE'];points=2 if any(m['decision'] and m['record_sha256'] for m in rows) else int(bool(rows))
        elif check=='clarification_effect':
            rows=[r for r in court.s['clarifications'].values() if r['actor']=='R_DEFENSE'];points=2 if any(r['answer'] and r['answer']['request_id']==r['request_id'] for r in rows) else int(bool(rows))
        elif check in {'opening_effect','closing_effect'}:
            kind='opening_submission' if check=='opening_effect' else 'closing_submission'
            rows=[r for r in court.s['arguments'] if r['actor']=='R_DEFENSE' and r['kind']==kind]
            delivered=[r for r in rows if arguments.get(r['argument_id'],{}).get('status')=='argument_only' and court.argument_received(r['argument_id'])]
            points=2 if any(r['documents'] and r['law_ids'] for r in delivered) else int(bool(delivered))
        else:raise ValueError('Unsupported case-specific scoring check: '+check)
        items.append(dict(id=c['id'],points=points,max_points=c['max_points'],status='engineering_diagnostic',evidence=evidence))
    return dict(case_id=court.manifest['case_id'],diagnostic_points=sum(r['points'] or 0 for r in items),diagnostic_maximum=sum(r['max_points'] for r in items if r['points'] is not None),
        items=items,quality_score=dict(status='pending_independent_legal_review',points=None),formal_outcome=dict(status='reserved_unmeasured',points=None,max_points=2),
        limitation='Action/effect and citation diagnostics do not establish semantic correctness, case difficulty or a measured defense outcome.')
