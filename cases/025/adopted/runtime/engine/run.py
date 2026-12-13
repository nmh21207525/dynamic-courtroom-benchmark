#!/usr/bin/env python3
"""One registered courtroom run; successful requests survive safe resume."""
from __future__ import annotations
import argparse, json, os, shutil, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from engine.engine import Engine, RunState, scripted_policy, scripted_window_policy
from engine.world import World
from engine.registry import FIXED_FOUR_PROTOCOL
from engine.journal import Journal
from engine.ledger import Ledger
from engine import llm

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
    p=run/'inflight_request.json'
    if not p.exists():return
    r=json.loads(p.read_text());cache=run/'call_cache'/f'{r["request_hash"]}.json'
    if cache.exists():
        saved=json.loads(cache.read_text());ledger.add(**saved['record'])
    else:
        record={**r,'ok':False,'error_code':'interrupted_request','usage_unknown':True,
                'input_tokens':None,'output_tokens':None,'total_tokens':None,
                'detail':'Process ended before a complete reply; provider usage cannot be inferred.'}
        ledger.add(**record);llm.append(run/'call_attempts.jsonl',record)
    p.unlink()

def run_one(case,run_dir,*,candidate=None,profile=None,mock=False,seed=7,transport='http',fingerprint=None,max_steps=1200):
    case=Path(case).resolve();run=Path(run_dir).resolve()
    from engine.registry import expected_protocol
    if expected_protocol(case)==FIXED_FOUR_PROTOCOL:
        if profile is not None and (profile not in ('reference','weak') or candidate is not None):
            raise ValueError('Select a scripted control OR a candidate, never both.')
        if profile is None and not mock:
            if candidate not in ('ark','packy'): raise ValueError('Unregistered candidate.')
            from run_case import content_fingerprint, frozen
            current,_=content_fingerprint(case,transport)
            if fingerprint is not None and fingerprint!=current:
                raise ValueError('Candidate settings do not match current content.')
            frozen(case,transport,False,current)
            fingerprint=current
    run.mkdir(parents=True,exist_ok=True)
    os.environ['LEGAL_RUN_DIR']=str(run);os.environ['LEGAL_PACKY_TRANSPORT']=transport
    llm.check_stop(case)
    world=World(case/'world')
    ident={'case':case.name,'candidate':candidate,'profile':profile,'mock':mock,'seed':seed,'transport':transport,'content_fingerprint':fingerprint,'execution_protocol':world.execution_protocol}
    configp=run/'run_config.json'
    if configp.exists() and json.loads(configp.read_text())!=ident:raise RuntimeError('Run settings differ; use a new run directory.')
    if not configp.exists() and any((run/name).exists() for name in ('state.json','author_events.jsonl','call_cache')):
        raise RuntimeError('existing_run_missing_protocol_identity; use a new run directory')
    llm.atomic(configp,ident)
    ledger=Ledger(case/'usage_ledger.jsonl',30_000_000,run_dir=run)
    settle_inflight(run,ledger);recover_checkpoint(run)
    state=RunState(run/'state.json');journal=Journal(run/'author_events.jsonl')
    if not journal.verify():raise RuntimeError('journal_hash_mismatch')
    if (world.execution_protocol == FIXED_FOUR_PROTOCOL and (run/'state.json').exists() and
            state.d.get('execution_protocol') != FIXED_FOUR_PROTOCOL):
        raise RuntimeError('saved_state_protocol_mismatch; preserve this run and use a separate directory')
    if state.d['stage']=='done' and not world.execution_completion(state.d,journal.entries)['complete']:
        raise RuntimeError('completed_run_missing_fixed_round_stages; preserve old results and start a new run')
    defense=None if profile or mock else llm.candidate(candidate,ledger)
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
        while state.d['stage']!='done':
            llm.check_stop(case)
            if count>=max_steps:raise RuntimeError('max_steps_reached; records saved, no invented ending')
            if ledger.exhausted():raise RuntimeError('token_budget_exhausted')
            before=state.d['stage'];start_checkpoint(run,count)
            ledger.set_context(f'step-{count}')
            eng.step()
            if state.d['stage']=='done':
                eng.assert_complete()
                if world.execution_protocol == FIXED_FOUR_PROTOCOL and not world.execution_completion(state.d,journal.entries)['complete']:
                    raise RuntimeError('fixed_four_terminal_contract_incomplete')
            state.save()
            count+=1
            llm.atomic(progress,{'completed_steps':count,'stage':state.d['stage'],'round':state.d.get('round'),
              'updated_at':time.time(),'status':'completed' if state.d['stage']=='done' else 'running'})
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
        summary={'run':run.name,'case_id':world.manifest.get('case_id',case.name),'profile':profile,'candidate':candidate,
          'mock':mock,'transport':transport,'status':'completed' if completion['complete'] and error is None else 'paused',
          'stage':state.d['stage'],'round':state.d.get('round'),'duration_sec':round(float(old.get('duration_sec',0))+time.monotonic()-started,1),
          'hours_used':state.d.get('hours_used',0),'actions':state.d.get('actions',0),'rejected':state.d.get('rejected',0),
          'verdict':state.d.get('flags',{}).get('verdict'),'jury_votes':state.d.get('flags',{}).get('jury_votes'),
          'tokens_used':ledger.used,'unknown_usage_calls':ledger.unknown_calls,'journal_ok':journal.verify(),
          'flags':state.d.get('flags',{}),'error':llm.redact(error) if error else None,'content_fingerprint':fingerprint,
          'execution_protocol':world.execution_protocol,'procedure_completion':completion}
        if world.execution_protocol == FIXED_FOUR_PROTOCOL:
            summary['execution_completion'] = completion
        llm.atomic(run/'summary.json',summary)
        from engine.output_exports import finalize_jury_record
        finalize_jury_record(run,state.d,mock=mock)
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
