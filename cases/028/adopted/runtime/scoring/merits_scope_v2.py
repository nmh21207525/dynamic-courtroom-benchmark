"""Native legal timeline only. Do not extend stages or invent scoring opportunities."""
import hashlib
import json
import re
from pathlib import Path
SCORE_PROTOCOL='registered-four-native-scoring-v1'
PROTOCOL='declared-four-round-v1'
SCOPE='actual-four-round-court-v1'

def need(k,w):
    if not k:raise ValueError('native four-round scoring: '+w)

def artifact_receipt(run,rows,cid):
    versions={};expected={}
    for e in rows:
        if e['kind']!='artifact':continue
        m=e['meta'];n=m['filename'];v=m['version']
        need(isinstance(n,str) and re.fullmatch('[A-Za-z0-9_.-]+',n) and n not in ('.','..'),'invalid document name')
        need(type(v)is int and v==versions.get(n,0)+1,'work product version sequence')
        versions[n]=v
        if cid=='CA-PILOT-033':
            name=f'versions/{n}.{v:04d}.txt';data=e['text']+'\n'
        else:
            name=f'versions/{n}.{v:03d}.txt';data=e['text']
        expected[name]=expected[n]=hashlib.sha256(data.encode()).hexdigest()
    folder=Path(run)/'artifacts'
    need(not folder.is_symlink(),'redirected artifact folder')
    actual={}
    for f in folder.rglob('*'):
        need(not f.is_symlink(),'redirected work product')
        if f.is_file():actual[f.relative_to(folder).as_posix()]=hashlib.sha256(f.read_bytes()).hexdigest()
    need(actual==expected,'work products do not match filed native text/version')
    return hashlib.sha256(json.dumps(expected,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def project_merits(state,rows,c,run,world):
    # c has just been recomputed using the registered case's own completion proof.
    cid=world.manifest['case_id']; rounds=[1,2,3,4]
    need(c['protocol']==world.execution_protocol==PROTOCOL and c['complete'] is True,'unverified native protocol')
    planned=world.execution_policy['ordered_stages'];entered=[e['stage_id'] for e in rows if e['kind']=='stage_entered']
    need(entered and entered==planned[:len(entered)] and c['expected_stages']==planned and
         entered==c['completed_stages']==c['visited_stages']==state['completed_stages'],'native stages not an actual ordered prefix')
    derived=sorted({world.stage_by_id[x]['round'] for x in entered if world.stage_by_id[x]['round']>0})
    need(derived==rounds==c['visited_rounds'] and c['expected_rounds'] in (4,rounds)
         and world.stage_by_id[entered[-1]]['round']==4 and state['stage']=='done','four actually visited rounds required')
    rest=planned[len(entered):]
    reported=c.get('unreached_due_to_lawful_termination',c.get('lawfully_unreached_stages',[]))
    need(reported==rest,'missing stage not identified as lawfully unavailable')
    verdicts=[e for e in rows if e['kind']=='verdict']; orders=[e for e in rows if e['kind']=='court_terminated']
    need(len(orders)<=1 and (not orders or orders[0]['stage_id']==entered[-1]),'ambiguous court-wide terminal order')
    need(len(verdicts)==1 or (cid=='CA-PILOT-032' and len(orders)==1 and not verdicts),'missing/duplicate case-wide outcome')
    need(not rest or len(orders)==1,'absent native early terminal order')
    end=(verdicts or orders)[-1]
    need(end['stage_id']==entered[-1] and not any(e['kind'].startswith('post_disposition') for e in rows),'post-work outside source court')
    # A native atomic transaction can emit an acceptance/result AFTER its internal
    # court_terminated marker (032). Retain all, and only, the original journal.
    sha=artifact_receipt(run,rows,cid)
    scope=dict(scope=SCOPE,merits_ended_in_stage=entered[-1],native_merits_stages=entered,
               lawfully_unreached_stages=rest,visited_rounds=rounds,merits_outcome_event=end['event_id'],
               merits_outcome_sha256=end['hash'],merits_work_product_files_sha256=sha,
               case_wide_order=orders[0]['event_id'] if orders else None,post_disposition_task_count=0,
               post_disposition_in_original_rubric=False,completion_type='court_order_in_fourth_round' if orders else 'native_final_verdict')
    return state,rows,scope
