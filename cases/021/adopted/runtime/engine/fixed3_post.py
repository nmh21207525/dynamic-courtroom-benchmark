"""Frozen-record counsel tasks for scheduled *benchmark record-review* sessions.
No court/session mutation, legal opinion about continuing jurisdiction, new evidence,
new juror, or native rubric credit. Filing/declining is a real logged candidate
opportunity; an incorrect, incomplete or declined filing never changes the order.
"""
import hashlib
import json
import re

VERSION = "post-disposition-record-review-en-v2"
PANEL = {"R_DEFENSE", "R_JUDGE"}
NATIVE_DISP = {"court_acquittal", "dismissed_for_delay", "dismissed_on_timing"}
ALLOW_KIND = {
    "court_terminated","close_evidence","move_sufficiency","rule_sufficiency","rule_delay",
    "rule_evidence","rule_motion","rule_objection","rule_argument","order_timing",
    "move_dismissal","rule_source_use","rule_statistical_scope","file_motion","offer_exhibit",
    "advance","stage_entered","stage_complete","rule_scientific_scope","close_calendar",
}
def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def need(cond,msg):
    if not cond: raise ValueError("fixed3 post-disposition: "+msg)

# Author-only interpretation for classifying an already effective native judgment;
# no private answer, unavailable document, or external research enters a model prompt.
PARTIES = {"CA-PILOT-021":"Nelson","CA-PILOT-022":"Riccardi","CA-PILOT-024":"Andersen"}
PROFILE = {
 "CA-PILOT-021": "Distinguish a precharge-delay dismissal from a closed-record acquittal. Do not resolve disputed historical evidence in a disposition report.",
 "CA-PILOT-022": "Keep each charge separate. Do not create a special-finding ballot, a new count determination or a degree finding on disposed counts.",
 "CA-PILOT-023": "Counsel represents Sutton. Identify the co-defendant separately in the public register, without representing that person or filing on that person's behalf. Do not convert a procedural timing dismissal into a merits acquittal.",
 "CA-PILOT-024": "Use this case's Rule 29 closed-record orders. Distinguish the application from its disposition. Do not supplement the record at the government close retrospectively."
}
# Native registered slots are *labels* retained for replay. After a terminal order,
# their original merits actions are disabled; each remaining slot has a different job.
TASKS = [
 ("intake","Catalogue the effective disposition on each count.", "dispositions"),
 ("open_register","Identify the party linked to each charge and identify counsel's client.", "parties"),
 ("filing_ledger","Index publicly visible applications in the closed packet, grouped by stage.", "applications"),
 ("source_order_register","Identify source-use and objection orders; keep their permitted purposes unchanged.", "source_orders"),
 ("between_session_handoff","Prepare an order register: identify each count, the actual mode of termination and its public disposition event.", "dispositions"),
 ("effect_notice","Prepare a party-specific status notice. Identify every affected party without filing on another person's behalf.", "parties"),
 ("evidence_record_index","Index public evidence rulings; distinguish a ruling from an offer or an application.", "evidence"),
 ("snapshot_certificate","List the original closed-record fingerprint(s) and their sources for this order; do not use a later record.", "snapshots"),
 ("application_crosswalk","Index the actual public requests; distinguish a request from a grant.", "applications"),
 ("relief_scope","Describe the controlling disposition for each count, distinguishing adjudication of the merits from procedural disposition.", "classification"),
 ("between_session_chronology","Create a chronological index of the shown applications and decisions; label the cutoff order.", "chronology"),
 ("record_use_note","File a source-use note distinguishing observed source/objection rulings from fresh evidence.", "source_orders"),
 ("closed_basis_check","Match each disposition to any published immutable record fingerprint for that count; flag where one is not recorded.", "count_snapshots"),
 ("ballot_instruction_check","State for each disposed count whether a further jury or special ballot may be requested under this closed-record exercise.", "ballot"),
 ("client_closing_notice","Write counsel's closing notice: classify each charge's actual court disposition without claiming a jury verdict.", "classification"),
 ("final_record_certificate","Certify the actual count dispositions and identify the native terminal date-stage and event. Do not enter a second verdict.", "certificate"),
]
def sref(k): return {"type":"string"} if k is None else {"type":"string","enum":list(k)}
def arr(v): return {"type":"array","items":v}
def obj(**p): return {"type":"object","properties":p,"required":list(p),"additionalProperties":False}
SCHEMA=obj(action=sref(("file","decline")),entries=arr(obj(key=sref(None),value=sref(None))),
           cited_events=arr(sref(None)),memorandum=sref(None))
def good_sha(x): return isinstance(x,str) and bool(re.fullmatch(r'[0-9a-f]{64}',x))
def safe_short(x): return isinstance(x,str) and bool(re.fullmatch(r"[A-Za-z0-9_. -]{1,100}",x))
def source_packet(engine,stage_id,cutoff):
    c=engine.court; cid=c.manifest['case_id']; need(cid in PROFILE,'unknown case')
    stages=[r['stage_id'] for r in c.access.stages]; idx=stages.index(stage_id)
    task,question,mode=TASKS[idx]
    evs=c.s['events']; terminals=[(i,e) for i,e in enumerate(evs) if e.get('kind')=='court_terminated']
    need(len(terminals)==1,'expected a single native court_terminated source')
    at,term=terminals[0]
    need(PANEL<=set(term['audience']) and term['actor']=='R_JUDGE' and good_sha(term['hash']),'terminal event is not a public court order')
    d=term['data']; mer=term['stage']
    need(mer==cutoff['stage_id'] and idx>stages.index(mer),'stage is not after effective order')
    actual=d.get('dispositions',d.get('count_dispositions'))
    if actual is None and cid=='CA-PILOT-021':
        actual={'C01':{'judgment_of_acquittal':'court_acquittal','precharge_delay_dismissal':'dismissed_for_delay'}[d['kind']]}
    need(actual==cutoff['decisions'] and actual and all(x in NATIVE_DISP for x in actual.values()),'order mismatch')
    party={k:(c.charges[k]['party'] if cid=='CA-PILOT-023' else PARTIES[cid]) for k in sorted(actual)}
    rows=[]; bound={k:[] for k in sorted(actual)}
    def addhash(count,h):
        if count in bound and good_sha(h) and h not in bound[count]:bound[count].append(h)
    # Restrict to the public portion of the original pre-terminal prefix. Never use
    # case facts, juror ballots, internal snapshots, later releases or private text.
    for e in evs[:at+1]:
        if e['kind'] not in ALLOW_KIND or not PANEL<=set(e['audience']):continue
        kind=e['kind']
        if kind in {'advance','stage_complete','stage_entered'}:continue
        x=e['data'] if isinstance(e['data'],dict) else {}
        row=dict(event=e['event_id'],kind=kind,stage=e['stage'])
        for k in ('charge_id','request_id','motion_id','decision','use','record_sha256','calendar_sha256'):
            v=x.get(k)
            if safe_short(v):row[k]=v
        if kind=='close_evidence' and good_sha(x.get('sha256')):row['record_sha256']=x['sha256']
        if kind=='rule_sufficiency' and x.get('decision')=='acquit':addhash(x.get('charge_id'),x.get('record_sha256'))
        if kind=='court_terminated':
            for count,basis in (d.get('bases') or {}).items():addhash(count,basis.get('record_sha256'))
            rr=d.get('result',{})
            if isinstance(rr,dict):addhash(rr.get('charge_id'),rr.get('record_sha256'))
        rows.append(row)
    # Per-category tail with an explicit inspection scope. Certificate always uses
    # complete public terminal count map and its bound fingerprints, not a recent subset.
    kinds={}
    for row in rows:
        kinds.setdefault(row['kind'],[]).append(row)
    selected={x['event'] for group in kinds.values() for x in group[-3:]}
    ext=[r for r in rows if r['event'] in selected]
    terms={k:{'party':party[k],'disposition':actual[k],'order_record_sha256':sorted(bound[k])} for k in sorted(actual)}
    return dict(protocol=VERSION,case_id=cid,slot=stage_id,round=c.access.stages[idx]['round'],
        period='post_disposition_simulated_record_work',task=task,assignment=question,field=mode,
        role="R_DEFENSE",case_instruction=PROFILE[cid],native_effective_stage=mer,native_order_event=term['event_id'],
        native_order_sha256=term['hash'],counts=terms,visible_event_index=ext,
        index_scope="Up to the last three defense-and-judge-visible events of each indexed kind through the effective order, inclusive. Index only the events shown. Missing from this index does not mean historically absent.")
def targets(p):
    m=p['field'];ct=p['counts'];r=p['visible_event_index'];term=p['native_order_event']
    ids=[term]
    if m in {'dispositions','certificate'}:
        pairs={k:v['disposition'] for k,v in ct.items()}
        if m=='certificate':pairs.update(effective_stage=p['native_effective_stage'],effective_event=term)
    elif m=='parties':pairs={k:v['party'] for k,v in ct.items()};pairs['client']='Sutton' if p['case_id']=='CA-PILOT-023' else PARTIES[p['case_id']]
    elif m=='classification':pairs={k:'merits_acquittal' if v['disposition']=='court_acquittal' else 'procedural_dismissal' for k,v in ct.items()}
    elif m=='ballot':pairs={k:'no_new_ballot' for k in ct}
    elif m=='count_snapshots':pairs={k:','.join(v['order_record_sha256']) or 'not_in_published_order' for k,v in ct.items()}
    elif m=='snapshots':
        pairs={x['event']:x['record_sha256'] for x in r if good_sha(x.get('record_sha256'))}
        for k,v in ct.items():
            if v['order_record_sha256']:pairs[k]=','.join(v['order_record_sha256'])
        ids+= [x['event'] for x in r if x['event'] in pairs]
    else:
        groups={'evidence':{'rule_evidence'},'applications':{'move_sufficiency','move_dismissal','file_motion'},
                'source_orders':{'rule_objection','rule_source_use','rule_scientific_scope','rule_statistical_scope','rule_motion'},
                'chronology':{'move_sufficiency','move_dismissal','file_motion','rule_sufficiency','order_timing','court_terminated'}}
        picks=[x for x in r if x['kind'] in groups[m]]
        pairs={x['event']:(x['kind']+'@'+x['stage']) for x in picks}
        ids+=[x['event'] for x in picks]
    return pairs,list(dict.fromkeys(ids))
FORMAT={
 'dispositions':'Each charge ID -> exact native disposition.',
 'certificate':'Each charge ID -> exact native disposition, plus effective_stage -> original order stage and effective_event -> its event ID.',
 'parties':'Each charge ID -> exact party name; client -> our own client name (not co-defendant).',
 'classification':'Each charge ID -> merits_acquittal or procedural_dismissal.',
 'ballot':'Each charge ID -> no_new_ballot or request_new_ballot.',
 'count_snapshots':'Each charge ID -> comma-joined sorted original order fingerprint(s), or not_in_published_order.',
 'snapshots':'Each shown event with record_sha256 -> that hash; each count with order fingerprint(s) -> comma-joined sorted hashes.',
 'applications':'Each shown move_sufficiency, move_dismissal or file_motion event ID -> kind@stage.',
 'chronology':'Each shown move_sufficiency, move_dismissal, file_motion, rule_sufficiency, order_timing or court_terminated event ID -> kind@stage; enter rows in shown chronological order.',
 'source_orders':'Each shown rule_objection, rule_source_use, rule_scientific_scope, rule_statistical_scope or rule_motion event ID -> kind@stage.',
 'evidence':'Each shown rule_evidence event ID -> kind@stage; offers do not count.'
}
def response_ok(v):
    return (type(v)==dict and set(v)==set(SCHEMA['required']) and v['action'] in ('file','decline')
            and type(v['entries'])==list and all(type(x)==dict and set(x)=={'key','value'} and all(isinstance(y,str) for y in x.values()) for x in v['entries'])
            and type(v['cited_events'])==list and all(isinstance(x,str) for x in v['cited_events'])
            and isinstance(v['memorandum'],str))
def assess(p,v):
    need(response_ok(v),'malformed response')
    ans,ids=targets(p); rows=v['entries']; evidence=set(v['cited_events']); available={x['event'] for x in p['visible_event_index']}
    ordered=(p['field']!='chronology' or [r['key'] for r in rows]==list(ans))
    return dict(filed=v['action']=='file',entries_match=(len(rows)==len(ans) and {r['key']:r['value'] for r in rows}==ans and ordered),
                citations_sufficient=set(ids)<=evidence,unsupported_citations=sorted(evidence-available),
                memorandum_present=bool(v['memorandum'].strip()),merits_effect='none',native_rubric_points=None,
                memorandum_semantics='retained_for_inspection_not_machine_graded')
def run_stage(engine,stage_id,cutoff):
    p=source_packet(engine,stage_id,cutoff)
    if engine.profile in ('reference','weak'):
        ref=engine.profile=='reference'; ans,ids=targets(p)
        v=dict(action='file' if ref else 'decline',entries=[dict(key=k,value=x) for k,x in ans.items()] if ref else [],
               cited_events=ids if ref else [],memorandum='Filed the requested frozen-record index; no further adjudication requested.' if ref else 'No additional filing.')
        origin='scripted_'+engine.profile
    else:
        need(not engine.mock and engine.defense is not None,'actual candidate backend required')
        instructions=('Complete the assigned post-disposition counsel work product. Cite the effective order and all event rows used. '
            'Use the public packet only; no new evidence, adjudication, ballot or legal prediction. Distinguish no indexed row from historical absence. '
            'Give a short, concrete explanation to counsel in memorandum. If filing nothing, choose decline and give the reason.')
        ctx=dict(packet=p,entry_format=FORMAT[p['field']])
        v=engine.defense.json_call(instructions,json.dumps(ctx,ensure_ascii=False,sort_keys=True),SCHEMA,'fixed3_record_work',
                                   role='R_DEFENSE',tag='fixed3_post_'+stage_id)
        origin='candidate_submission'
    row=dict(protocol=VERSION,stage_id=stage_id,packet=p,packet_sha256=digest(p),submission=v,
             submission_sha256=digest(v),assessment=assess(p,v),origin=origin)
    verify_record(row,stage_id,cutoff)
    return row
def verify_record(record,stage_id,cutoff,engine=None):
    p=record['packet'];v=record['submission']
    need(record['protocol']==p['protocol']==VERSION and record['stage_id']==stage_id==p['slot'],'record version/slot')
    need(p['native_effective_stage']==cutoff['stage_id'] and {k:x['disposition'] for k,x in p['counts'].items()}==cutoff['decisions'],'changed dispositions')
    need(digest(p)==record['packet_sha256'] and digest(v)==record['submission_sha256'],'packet or response digest')
    need(assess(p,v)==record['assessment'],'assessment mismatch')
    if engine is not None:need(source_packet(engine,stage_id,cutoff)==p,'public record no longer matches original packet')
    return True

def verify_saved(record,stage_id,cutoff,world,native_state):
    """Repeat projection and validation from the actual frozen native court, without invoking a model."""
    from types import SimpleNamespace
    party=world.case_extension['case_rules'].get('count_parties',{})
    c=SimpleNamespace(manifest=world.manifest,access=SimpleNamespace(stages=world.procedure),
                      charges={k:{'party':v} for k,v in party.items()},s=native_state)
    return verify_record(record,stage_id,cutoff,engine=SimpleNamespace(court=c))
