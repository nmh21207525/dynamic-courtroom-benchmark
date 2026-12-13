#!/usr/bin/env python3
"""One registered courtroom run; successful requests survive safe resume."""
from __future__ import annotations
import argparse, json, os, shutil, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from engine.engine import Engine, RunState, scripted_policy, scripted_window_policy
from engine.world import World, EXECUTION_PROTOCOL
from engine.journal import Journal
from engine.ledger import Ledger
from engine import llm
from engine.agent_control import verified_failure

# Original state saving is retained. A whole-step filesystem checkpoint prevents
# a transport interruption in an objection window from accepting half a step.
MANAGED=('state.json','author_events.jsonl','artifacts','jury_record.json','progress.json')
def _copy(src,dst):
    if src.is_dir():shutil.copytree(src,dst)
    else:dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
def start_checkpoint(run,step):
    tmp=run/'.checkpoint-building'; final=run/'.step-checkpoint'
    if tmp.exists():shutil.rmtree(tmp)
    if final.exists():raise RuntimeError('unrecovered_step_checkpoint')
    tmp.mkdir()
    for name in MANAGED:
        if (run/name).exists():_copy(run/name,tmp/name)
    llm.atomic(tmp/'checkpoint.json',{'step':step})
    tmp.rename(final)
def recover_checkpoint(run):
    cp=run/'.step-checkpoint'
    if not cp.exists():return
    archive=run/'interrupted_steps'/time.strftime('%Y%m%dT%H%M%S')
    if archive.exists():archive=archive.with_name(archive.name+f'-{time.time_ns()}')
    archive.mkdir(parents=True)
    for name in MANAGED:
        current=run/name
        if current.exists():
            _copy(current,archive/name)
            if current.is_dir():shutil.rmtree(current)
            else:current.unlink()
        if (cp/name).exists():_copy(cp/name,current)
    llm.atomic(archive/'recovery.json',{'restored_step':json.loads((cp/'checkpoint.json').read_text())['step'],
      'note':'Only the incomplete step is rolled back; API replies and usage remain in call_cache and logs.'})
    shutil.rmtree(cp)
    print('[resume] Restored the last completed step; successful cached replies are reused.',flush=True)
def commit_checkpoint(run):
    shutil.rmtree(run/'.step-checkpoint')
def settle_inflight(run,ledger):
    from .timeout_recovery import prepare_resume
    if prepare_resume(run,ledger):return
    if (run/'unknown_dispatch.json').exists():
        raise RuntimeError('unknown_dispatch_requires_reconciliation')
    p=run/'inflight_request.json'
    if not p.exists():return
    r=json.loads(p.read_text());cache=run/'call_cache'/f'{r["request_hash"]}.json'
    if cache.exists():
        saved=json.loads(cache.read_text());ledger.add(**saved['record'])
    else:
        record={**r,'ok':False,'error_code':'interrupted_request','usage_unknown':True,
                'input_tokens':None,'output_tokens':None,'total_tokens':None,
                'detail':'Process ended before a complete reply; dispatch outcome is unknown and must not be resent.'}
        ledger.add(**record);llm.append(run/'call_attempts.jsonl',record)
        llm.atomic(run/'unknown_dispatch.json',record)
        p.unlink()
        raise RuntimeError('unknown_dispatch_requires_reconciliation')
    p.unlink()

def run_one(case,run_dir,*,candidate=None,profile=None,mock=False,seed=7,transport='http',fingerprint=None,max_steps=None,effort='high'):
    case=Path(case).resolve();run=Path(run_dir).resolve();run.mkdir(parents=True,exist_ok=True)
    os.environ['LEGAL_RUN_DIR']=str(run);os.environ['LEGAL_PACKY_TRANSPORT']=transport
    llm.check_stop(case)
    world=World(case/'world')
    ident={'case':case.name,'candidate':candidate,'profile':profile,'mock':mock,'seed':seed,'transport':transport,'effort':effort,'content_fingerprint':fingerprint,'execution_protocol':world.execution_protocol}
    configp=run/'run_config.json'
    if configp.exists() and json.loads(configp.read_text())!=ident:raise RuntimeError('Run settings differ; use a new run directory.')
    if not configp.exists() and any((run/name).exists() for name in ('state.json','author_events.jsonl','call_cache')):
        raise RuntimeError('existing_run_missing_protocol_identity; use a new run directory')
    llm.atomic(configp,ident)
    ledger=Ledger(run/'usage_ledger.jsonl',None,run_dir=run,case_cap=None)
    settle_inflight(run,ledger);recover_checkpoint(run)
    state=RunState(run/'state.json');journal=Journal(run/'author_events.jsonl')
    if not journal.verify():raise RuntimeError('journal_hash_mismatch')
    if state.d['stage']=='done' and not world.execution_completion(state.d,journal.entries)['complete']:
        raise RuntimeError('completed_run_missing_fixed_round_stages; preserve old results and start a new run')
    defense=None if profile or mock else llm.candidate(candidate,ledger,effort=effort)
    env=None if mock else llm.environment('packy',ledger,effort='high')
    eng=Engine(world,state,journal,defense_backend=defense,env_backend=env,judge_backend=env,mock=mock,seed=seed)
    actual_profile=profile or ('reference' if mock else None)
    if hasattr(eng,'configure_profile'): eng.configure_profile(actual_profile)
    if actual_profile:
        eng.defense_action=lambda:scripted_policy(eng,actual_profile)
        eng.window_policy=lambda target:scripted_window_policy(eng,actual_profile,target)
    state.save()
    started=time.monotonic();error=None
    progress=run/'progress.json'
    count=int(json.loads(progress.read_text()).get('completed_steps',0)) if progress.exists() else 0
    if state.d['stage']=='done':
        print(f'[reuse] {case.name}/{run.name} is complete; no new model calls.',flush=True)
    try:
        if state.d['stage']=='done':eng.assert_complete()
        while state.d['stage']!='done' and not verified_failure(state.d,journal.entries):
            llm.check_stop(case)
            if max_steps is not None and count>=max_steps:raise RuntimeError('configured_step_limit_reached; records saved, no invented ending')
            if ledger.exhausted():raise RuntimeError('token_budget_exhausted')
            before=state.d['stage'];start_checkpoint(run,count)
            ledger.set_context(f'step-{count}')
            eng.step()
            if state.d['stage']=='done':eng.assert_complete()
            state.save()
            failure=verified_failure(state.d,journal.entries)
            if failure is None:count+=1
            done_status='agent_failure' if state.d.get('flags',{}).get('agent_failure') else 'completed'
            llm.atomic(progress,{'completed_steps':count,'stage':state.d['stage'],'round':state.d.get('round'),
              'updated_at':time.time(),'status':done_status if state.d['stage']=='done' or failure else 'running',
              **({'early_termination':failure} if failure else {})})
            commit_checkpoint(run)
            if state.d['stage']!=before:
                print(f'[stage] {case.name}/{run.name}: {before} -> {state.d["stage"]} | steps={count}',flush=True)
    except BaseException as e:
        error=e
        recover_checkpoint(run)
        state=RunState(run/'state.json');journal=Journal(run/'author_events.jsonl')
        # A completed-step cursor is recovered from the checkpoint rather than
        # trusting an interrupted in-memory increment.
        prior=json.loads(progress.read_text()) if progress.exists() else {}
        llm.atomic(progress,{**prior,'stage':state.d['stage'],'status':'paused','error':llm.redact(e)})
    finally:
        old=json.loads((run/'summary.json').read_text()) if (run/'summary.json').exists() else {}
        completion=world.execution_completion(state.d,journal.entries)
        failure=verified_failure(state.d,journal.entries) if error is None else None
        final_status=('agent_failure' if error is None and (failure or completion['complete'] and state.d.get('flags',{}).get('agent_failure'))
                      else 'completed' if completion['complete'] and error is None else 'paused')
        summary={'run':run.name,'case_id':world.manifest.get('case_id',case.name),'profile':profile,'candidate':candidate,
          'mock':mock,'transport':transport,'status':final_status,
          'stage':state.d['stage'],'round':state.d.get('round'),'duration_sec':round(float(old.get('duration_sec',0))+time.monotonic()-started,1),
          'hours_used':state.d.get('hours_used',0),'actions':state.d.get('actions',0),'rejected':state.d.get('rejected',0),
          'verdict':state.d.get('flags',{}).get('verdict'),'jury_votes':state.d.get('flags',{}).get('jury_votes'),
          'tokens_used':ledger.used,'unknown_usage_calls':ledger.unknown_calls,'journal_ok':journal.verify(),
          'flags':state.d.get('flags',{}),'error':llm.redact(error) if error else None,'content_fingerprint':fingerprint,
          'execution_protocol':world.execution_protocol,'procedure_completion':completion}
        if failure:summary.update(early_termination=failure,independent_dual_scoring_required=True)
        llm.atomic(run/'summary.json',summary)
        from engine.output_exports import configured_jurors, finalize_jury_record
        finalize_jury_record(run,state.d,mock=mock,expected_jurors=configured_jurors(world))
        try:
            from reporting import render_run,render_case
            render_run(case,run);render_case(case)
        except (ImportError,FileNotFoundError):pass
    if error:raise error
    return summary

def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--case',type=Path,required=True);ap.add_argument('--run-dir',type=Path,required=True)
    ap.add_argument('--candidate',choices=('packy','ark'));ap.add_argument('--profile',choices=('reference','weak'))
    ap.add_argument('--mock',action='store_true');ap.add_argument('--transport',choices=('http','codex_cli'),default='http')
    args=ap.parse_args(argv)
    if not args.candidate and not args.profile:ap.error('--candidate or --profile is required')
    run_one(args.case,args.run_dir,candidate=args.candidate,profile=args.profile,mock=args.mock,transport=args.transport)
if __name__=='__main__':main()
