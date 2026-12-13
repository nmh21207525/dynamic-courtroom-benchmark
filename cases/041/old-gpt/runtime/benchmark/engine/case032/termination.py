"""Validate actual four-round completion and the closed-record terminal path."""
import hashlib,json
def digest(v):return hashlib.sha256(json.dumps(v,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def normal_completion(world,state,events):
    raw=state.get('case_extension',{}).get('court_state',{});jurors={r for r in world.roles if r.startswith('R_JUROR_')};closed=raw.get('count_closure');count_votes=raw.get('count_votes',{})
    closures=raw.get('closures',{})
    for stage in ('r4_close_prosecution','r4_final_record'):
        record=closures.get(stage, {})
        if record.get('stage')!=stage or record.get('sha256')!=digest({k:v for k,v in record.items() if k!='sha256'}):
            return False
    if not closed or closed.get('sha256')!=digest(count_votes) or closed.get('votes')!=count_votes or set(count_votes)!=jurors:return False
    ballots=[e for e in events if e.get('kind')=='jury_vote'];opens=[i for i,e in enumerate(events) if e.get('kind')=='open_allegation_phase']
    if len(ballots)!=len(jurors) or {e['actor'] for e in ballots}!=jurors or len(opens)!=1:return False
    if not all(i<opens[0] for i,e in enumerate(events) if e.get('kind')=='jury_vote'):return False
    if raw.get('jury_phase')=='complete':return not raw.get('votes') and raw.get('allegation_evidence_closure') is None and not any(e.get('kind')=='allegation_vote' for e in events)
    if raw.get('jury_phase')!='allegations':return False
    allegation=raw.get('allegation_evidence_closure',{});votes=raw.get('votes',{});later=[e for e in events if e.get('kind')=='allegation_vote'];views=state['case_extension'].get('juror_phase_views',{})
    return bool(allegation.get('sha256')==digest(allegation.get('evidence')) and raw.get('allegation_arguments_closed') and set(votes)==jurors and len(later)==len(jurors) and {e['actor'] for e in later}==jurors and all(i>opens[0] for i,e in enumerate(events) if e.get('kind')=='allegation_vote') and set(views)==jurors and all(set(v)>={'counts','allegations'} and v['allegations']['count_vote_hash']==closed['sha256'] for v in views.values()))
def completion_if_terminated(world,state,events):
    raw=state.get('case_extension',{}).get('court_state',{});term=raw.get('termination')
    if term is None:return None
    expected=world.execution_policy['ordered_stages'];completed=state.get('completed_stages',[]);visited=list(dict.fromkeys(e.get('stage_id') for e in events if e.get('kind')=='stage_entered'));stage=term.get('stage');flags=state.get('flags',{});counts={r['charge_id'] for r in world.manifest['charges']};ds=raw.get('dispositions',{});valid=counts==set(ds) and all(v=='court_acquittal' for v in ds.values())
    def actual_ruling(matter,decision):
        for r in raw.get('sufficiency',{}).values():
            if r.get('charge_id')!=matter or r.get('decision')!=decision:continue
            closed=raw.get('closures',{}).get(r['stage'],{})
            if (r['record_sha256']==closed.get('sha256')==digest({k:v for k,v in closed.items() if k!='sha256'}) and any(e.get('kind')=='rule_sufficiency' and e.get('meta',{}).get('result',{}).get('request_id')==r['request_id'] and e['meta']['result'].get('decision')==decision for e in events)):return True
        return False
    valid &= all(actual_ruling(k,'acquit') for k in ds)
    allegations=raw.get('allegation_dispositions',{});valid &= set(allegations)==set(world.case_extension['case_rules']['allegation_predicates'])
    for aid,value in allegations.items():
        if value=='court_not_true':valid &= actual_ruling(aid,'acquit')
        elif value=='not_submitted_statutory_eligibility':valid &= aid=='A07' and bool(raw.get('firearm_eligibility')) and any(e.get('kind')=='rule_firearm_eligibility' for e in events)
        else:valid &= value=='not_applicable_without_predicate'
    valid &= (term.get('kind')=='all_counts_terminated_by_court' and term.get('count_dispositions')==ds and term.get('allegation_dispositions')==allegations and raw.get('verdict')=={**ds,**allegations} and flags.get('verdict_dispositions')==raw.get('verdict') and flags.get('count_dispositions')==ds and flags.get('allegation_dispositions')==allegations)
    basis=term.get('basis',{});r=raw.get('sufficiency',{}).get(basis.get('request_id'),{});valid &= basis.get('action')=='rule_sufficiency' and r.get('stage')==stage and r.get('decision')=='acquit' and r.get('record_sha256')==basis.get('record_sha256')
    rounds=sorted({world.stage_by_id[s]['round'] for s in visited if s in world.stage_by_id and world.stage_by_id[s]['round']>0})
    valid &= rounds==world.execution_policy['required_rounds'] and stage in {'r4_close_prosecution','r4_final_record'}
    complete=(valid and state.get('stage')=='done' and state.get('execution_protocol')==world.execution_protocol and flags.get('termination_reason')=='all_counts_terminated' and flags.get('verdict_done') and set(flags.get('verdict',{}))==counts and all(v=='not_guilty' for v in flags['verdict'].values()) and stage in expected and completed==expected[:expected.index(stage)+1] and visited==completed and any(e.get('kind')=='court_terminated' and e.get('actor')=='R_JUDGE' and e.get('meta',{}).get('result')==term for e in events) and not raw.get('votes') and not raw.get('count_votes') and not any(e.get('kind') in {'jury_vote','allegation_vote'} for e in events))
    return dict(protocol=world.execution_protocol,expected_rounds=world.execution_policy['required_rounds'],visited_rounds=rounds,expected_stages=expected,visited_stages=visited,completed_stages=completed,missing_stages=[],unreached_due_to_lawful_termination=expected[len(completed):],termination=term,complete=bool(complete),completion_basis='Actual closed-record court dispositions after the required four rounds. Earlier genuine argument receipts remain and inapplicable jury phases are skipped.')
