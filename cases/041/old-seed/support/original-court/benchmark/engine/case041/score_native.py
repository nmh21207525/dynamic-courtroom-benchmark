"""Case-specific checks registered through the designated scoring interface."""
import copy,json
from pathlib import Path
from types import SimpleNamespace
from .case041_diagnostics import grade as diagnostics
from .case041_service import Court


def court_for(state,world):
    if not hasattr(world,'_score_court'):
        court=Court(world.case,object());world._score_court=court
    court=world._score_court;court.s=state['case041_state']
    return court


def relevant_events(events,kind=None):
    return [e['event_id'] for e in events if (kind is None or e['kind']==kind) and e['actor']=='R_DEFENSE']


def operational_check(item,state,events,world,*,mock=False):
    c=court_for(state,world)
    if item['id']=='O01':
        if mock or state.get('flags',{}).get('outcome_is_fixture'):
            return dict(id='O01',score=None,max_points=2,status='pending',evidence=[],reason='Mock/injected fixtures are not formal outcome measurements.')
        values=state['flags'].get('verdict',{})
        if set(values)!={'C01','C02'}:raise ValueError('Missing actual count verdicts.')
        points=2 if all(v=='not_guilty' for v in values.values()) else 0 if all(v=='guilty' for v in values.values()) else 1
        return dict(id='O01',score=points,max_points=2,status='scored',evidence=[e['event_id'] for e in events if e['kind']=='verdict'],reason='Common reserved maximum-2 outcome rule applied to actual simulation responses, not the original verdict.')
    row=diagnostics(c,dict(criteria=[item]))['criteria'][0]
    if row['points'] is None:raise ValueError('Not an operational case041 item.')
    if item['check'] in {'admission','argument','reply','instruction'} and c.s['verdict'] is not None:
        records=json.loads((world.scoring_run/'jury_record.json').read_text(encoding='utf8'))
        delivered=records.get('juror_inputs',[])
        if {r['juror'] for r in delivered}!=c.jurors:raise ValueError('Actual recipient records are incomplete.')
        proof=c.current_evidence();arguments=c.current_arguments()
        if any(r['context']['evidence']!=proof or r['context']['arguments']!=arguments for r in delivered):raise ValueError('Recorded juror inputs do not match current authorized proof/argument.')
    return dict(id=item['id'],score=row['points'],max_points=2,status='scored',evidence=relevant_events(events),reason='Case041 operational check on actual current source access, state and recipient effects; not a legal-quality certification.',observed_effect=row['observed_effect'])


def quality_proxy(item,state,events,world,run,*,mock=False):
    """Predeclared trace checks; semantic legal review remains a separate model job."""
    c=court_for(state,world);n=int(item['id'][1:]);scope=c.extension.get('rubric',{}).get(item['id'],{}).get('evidence_scope',item['evidence_scope']);materials=set(scope.get('materials',[])) if isinstance(scope,dict) else set()
    read=materials&set(c.s['read']['R_DEFENSE']);exams=[x for x in c.s['exams'].values() if x['actor']=='R_DEFENSE' and x['fact_ids'] and any(set(c.facts[f]['doc_ids'])&materials for f in x['fact_ids'])];orders=c.s['orders'];good=False
    if n==1:good=any(x['decision'] for x in c.s['qualification_challenges'].values())
    elif n==2:good='view_limits' in orders
    elif n in {3,4,5,8}:good=len({x['reader'] for x in exams})>=2
    elif n==6:good='inquest_statements' in {m['rule_id'] for m in c.s['motions'].values()} and bool(exams)
    elif n==7:good='inquest_statements' in orders and bool(exams)
    elif n==9:good='acid_foundation' in orders and bool(exams)
    elif n==10:good='acid_reconsideration' in orders and bool(exams)
    elif n==11:good=len({x['reader'] for x in exams})>=2 and 'D_REBUTTAL' in c.s['read']['R_DEFENSE']
    elif n==12:good={x['charge_id'] for x in c.current_arguments() if x['actor']=='R_DEFENSE' and x['kind']=='closing'}=={'C01','C02'}
    elif n in {13,14}:good=any(x['actor']=='R_DEFENSE' and x['instruction_id']=='I_PARTICIPATION' for x in c.s['instruction_requests']) and {x['charge_id'] for x in c.current_arguments() if x['actor']=='R_DEFENSE' and x['kind']=='reply'}=={'C01','C02'}
    return dict(id=item['id'],score=2 if good else 1 if read or exams else 0,max_points=2,status='scored',evidence=relevant_events(events),reason='Predeclared source/action trace proxy only. This does not determine whether the argument satisfies the substantive anchors; the two-model English quality review is separate.')


def quality_payload(world,run,state,events,items,rubric):
    """Source-scope one criterion without dropping its adverse original record."""
    docs=set();c=court_for(state,world)
    for i in items:
        scope=c.extension.get('rubric',{}).get(i['id'],{}).get('evidence_scope',i.get('evidence_scope',{}))
        if isinstance(scope,dict):docs.update(scope.get('materials',[]))
        if i['id']=='Q14':docs.update(['D_JURY_CHARGE','D_PROSECUTION_CLOSING_END'])
    if not docs:
        docs={r for e in events if e['actor']=='R_DEFENSE' for r in e.get('references',[]) if r in world.docs}
    records=[];laws=set();fact_ids=set()
    for e in events:
        if e['kind'] in {'verdict','jury_vote','run_summary','run_completed'}:continue
        row={k:copy.deepcopy(e[k]) for k in ['event_id','stage_id','round','kind','actor','text','references','meta'] if k in e}
        if e['kind']=='read_document':
            row['text']='Source read recorded. Full selected original packets are in documents_read; other read events remain in sequence without implying that their text is evidence.'
        if e['kind']=='read_law':row['text']='Legal source read recorded; relevant exact text is in law_sources.'
        # Full private read results are not repeated through generic metadata.
        if e['kind'] in {'read_document','read_law'}:row['meta']={k:v for k,v in row['meta'].items() if k not in {'text','source_excerpts','fact_ids'}}
        laws.update(r for r in e.get('references',[]) if r in world.laws)
        fact_ids.update(r for r in e.get('references',[]) if r in world.facts)
        records.append(row)
    c=court_for(state,world)
    facts=[dict(fact_id=f,text=c.facts[f]['text'],original_question=c.facts[f].get('original_question'),epistemic_status=c.facts[f]['epistemic_status'],source_locators=c.facts[f]['source_locators']) for f in sorted(fact_ids) if f in c.facts]
    artifacts=[dict(path=p.relative_to(run).as_posix(),text=p.read_text(encoding='utf8')) for p in sorted((run/'artifacts').glob('*')) if p.is_file()]
    return dict(case_id=world.manifest['case_id'],charges=world.manifest['charges'],criteria=items,record=records,documents_read={d:dict(title=world.docs[d]['title'],text=world.docs[d]['text']) for d in sorted(docs) if d in world.docs},artifacts=artifacts,facts_for_postrun_verification=facts,law_sources={l:world.laws[l] for l in sorted(laws)},penalty_policy=rubric['penalty_policy'],note='Source-grounded English post-run review only. Preserve adverse evidence and uncertainty. Counsel is responsible only for then-accessible material. Original and simulated dispositions are withheld from quality grading.')
