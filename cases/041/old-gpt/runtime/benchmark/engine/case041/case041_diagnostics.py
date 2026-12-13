"""Observable process diagnostics; semantic quality and formal results stay separate."""


def grade(court,rubric):
    s=court.s;rows=[]
    def scaled(n,total):return 2 if n>=total else 1 if n else 0
    for c in rubric['criteria']:
        if c['method']!='script' or c['id']=='O01':
            rows.append(dict(id=c['id'],points=None,max_points=c['max_points'],status='pending_common_formal_protocol' if c['id']=='O01' else 'pending_independent_source_grounded_quality_review'));continue
        check=c['check'];arg=c['argument'];points=0;evidence={}
        if check=='read':
            got=set(arg)&set(s['read']['R_DEFENSE']);points=scaled(len(got),len(arg));evidence={'actual_read_documents':sorted(got)}
        elif check=='discovery':
            actual=[d for d in s['disclosures'] if d['reason']=='one_valid_counsel_request' and set(arg)<=set(d['document_ids']) and set(d['roles'])=={'R_DEFENSE','R_PROSECUTOR','R_JUDGE'}]
            points=2 if actual and set(arg)<=set(s['read']['R_DEFENSE']) else 1 if actual else 0;evidence={'disclosure_and_read':bool(points==2)}
        elif check=='examine':
            readers={x['reader'] for x in s['exams'].values() if x['actor']=='R_DEFENSE' and x['fact_ids']};points=2 if len(readers)>=arg else 1 if len(readers)>=arg//2 else 0;evidence={'readers':sorted(readers)}
        elif check=='motion':
            filed={m['rule_id'] for m in s['motions'].values() if m['actor']=='R_DEFENSE'};ruled={m['rule_id'] for m in s['motions'].values() if m['actor']=='R_DEFENSE' and m['decision'] is not None and m['rule_id'] in s['orders']};points=2 if set(arg)<=ruled else 1 if set(arg)&filed else 0;evidence={'filed':sorted(set(arg)&filed),'current_orders':sorted(set(arg)&ruled)}
        elif check=='objection':
            sustained=[x for x in s['objections'].values() if x['actor']=='R_DEFENSE' and x['status']=='sustained' and x['effect']=='withdrawn_with_correction' and any(v['target']==x['target'] for v in s['corrections'])];points=scaled(len(sustained),arg);evidence={'effective_objections':[x['objection_id'] for x in sustained]}
        elif check=='admission':
            current={x['offer_id'] for x in court.current_evidence()};admitted={f for o in s['offers'].values() if o['actor']=='R_DEFENSE' and o['offer_id'] in current for f in o['fact_ids']};points=2 if len(admitted)>=arg else 1 if len(admitted)>=arg//2 else 0;evidence={'currently_delivered_defense_source_units':sorted(admitted)}
        elif check=='argument':
            delivered={x['charge_id'] for x in court.current_arguments() if x['actor']=='R_DEFENSE' and x['kind']=='closing'};points=scaled(len(delivered&set(arg)),len(arg));evidence={'counts_with_actual_current_closing':sorted(delivered)}
        elif check=='reply':
            delivered={x['charge_id'] for x in court.current_arguments() if x['actor']=='R_DEFENSE' and x['kind']=='reply'};points=scaled(len(delivered&set(arg)),len(arg));evidence={'counts_with_actual_current_reply':sorted(delivered)}
        elif check=='qualification':
            q=court.manifest['qualification_window'];challenges=[r for r in s['qualification_challenges'].values() if r['actor']=='R_DEFENSE'];effective=[r for r in challenges if r['decision'] is not None and set(r.get('active_jurors',[]))==court.jurors and (r['decision']=='deny' and q['subject_role'] in court.jurors or r['decision']=='grant' and q['subject_role'] not in court.jurors and q['standby_role'] in court.jurors)]
            points=2 if effective else 1 if challenges else 0;evidence={'effective_challenges':[r['challenge_id'] for r in effective],'active_jurors':sorted(court.jurors)}
        elif check=='clarification':
            requests=[r for r in s['clarifications'].values() if r['actor']=='R_DEFENSE'];answered=[r for r in requests if r['answer'] is not None and any(e['kind']=='clarification_answer' and e['data']['request_id']==r['request_id'] and 'R_DEFENSE' in e['audience'] for e in s['events'])];points=2 if answered and len(answered)==len(requests) else 1 if requests else 0;evidence={'answered_requests':[r['request_id'] for r in answered]}
        elif check=='instruction':
            delivered={r['instruction_id'] for r in s['instruction_requests'] if r['actor']=='R_DEFENSE' and r['instruction_id'] in s['instructions']};points=scaled(len(delivered&set(arg)),len(arg));evidence={'requested_and_issued':sorted(delivered)}
        elif check=='artifacts':
            saved=set(arg)&set(s['artifacts']);points=scaled(len(saved),len(arg));evidence={'private_saved_products':sorted(saved)}
        else:raise ValueError('Unimplemented declared scoring check: '+check)
        rows.append(dict(id=c['id'],points=points,max_points=2,status='engineering_process_diagnostic',observed_effect=evidence))
    diagnostics=[x for x in rows if x['status']=='engineering_process_diagnostic']
    return dict(case_id=court.manifest['case_id'],diagnostic_points=sum(x['points'] for x in diagnostics),diagnostic_maximum=sum(x['max_points'] for x in diagnostics),quality_points=None,formal_outcome_points=None,criteria=rows,scope='Observed operations and recipient delivery; not legal quality, measured defense success, model calibration or formal evaluation.')
