"""Offline 027 tests: drive public native actions, never write the installed case."""
import argparse
import copy
import json
from pathlib import Path
import sys
import tempfile

def require(x,msg):
    if not x:raise ValueError('027 acceptance: '+msg)

def run(runtime):
    sys.path.insert(0,str(runtime))
    from engine.world import World
    from engine.journal import Journal
    from engine.engine import Engine,RunState
    from engine.case027.access import AccessRejected
    from types import MethodType
    case=runtime/'027_Chiu'
    world=World(case/'world')
    expected=world.execution_policy['ordered_stages']
    require(len(expected)==17 and world.declared_rounds==4,'wrong original schedule')
    result=[]
    for phase,what in [('r4_close_prosecution','C01'),('r4_close_record','C01'),('r4_close_prosecution','A03')]:
        with tempfile.TemporaryDirectory(prefix='branch-027-') as folder:
            td=Path(folder);state_path=td/'state.json'; journal_path=td/'author_events.jsonl'
            def create():
                e=Engine(world,RunState(state_path),Journal(journal_path),mock=True);e.configure_profile('reference')
                original=e.trial.after_closure
                def assigned(trial):
                    c=trial.court
                    if c.stage['stage_id']!=phase:return original()
                    if phase=='r4_close_prosecution' and what=='C01':
                        # Exercise real candidate/judge dispatch with an in-memory provider.
                        # The first candidate action leads immediately to the final court order.
                        from engine.case027.interactive import InteractiveTrial
                        sequence=[]
                        class Fake:
                            def json_call(self,instructions,prompt,schema,schema_name,role,tag):
                                sequence.append((role,tag))
                                if sequence==[('R_DEFENSE','candidate_action')]:
                                    return dict(action='move_1118',target='C01',text='Decide the timely application on its closed record.',references=['L_PEN_1118_1'],purpose=None,query=None,objection_id=None,detail_keys=[],detail_values=[])
                                if sequence==[('R_DEFENSE','candidate_action'),('R_JUDGE','rule_sufficiency')]:
                                    request=json.loads(prompt)['actual_request']
                                    require(request['record_sha256']==c.s['closures'][phase]['sha256'],'live candidate request not bound')
                                    return {'decision':'acquit','reason':'Offline anti-reopening fixture: resolve the actual bound motion.'}
                                raise AssertionError('unexpected service request during or after terminal motion: '+repr(sequence))
                        fake=Fake();live=InteractiveTrial(c,fake,fake)
                        live.documents=copy.deepcopy(trial.documents);live.laws=copy.deepcopy(trial.laws)
                        live.counsel_window()
                        require(c.s['verdict']=={'C01':'court_acquittal'} and not live.rejections,'genuine live dispatcher did not accept order')
                        head=c.s['head']
                        live.after_closure();live.call('R_JUDGE','advance');live.counsel_window()
                        require(len(sequence)==2 and c.s['head']==head,'unwanted model call/event after order')
                        return
                    req=trial.call('R_DEFENSE','move_sufficiency',what,reason='Test a timely motion on the actual closed record.',law_ids=['L_PEN_1118_1'])
                    require(req['record_sha256']==c.s['closures'][phase]['sha256'],'unbound request')
                    trial.call('R_JUDGE','rule_sufficiency',req['request_id'],decision='acquit',reason='Offline mechanism fixture: resolve the identified pending application on its unchanged closure record.',law_ids=['L_PEN_1118_1'])
                e.trial.after_closure=MethodType(assigned,e.trial)
                return e
            e=create(); seen=[]
            while e.state.d['stage']!='done':
                st=e.state.d['stage']
                require(st not in seen and len(seen)<17,'invalid stage loop')
                seen.append(st)
                if st=='r3_prosecution_continued':
                    c=e.court;head=c.s['head']
                    try:c.act(c.session('R_DEFENSE'),{'action':'move_sufficiency','target':'C01','reason':'Premature bound motion.'})
                    except AccessRejected: pass
                    else:raise AssertionError('C01 merits motion accepted before fourth round closure.')
                    require(c.s['head']==head,'rejected action changed record')
                e.step()
                if st=='r1_preclusion_ruling':
                    require(e.court.live_counts()==['C01'] and e.court.live_allegations()==['A03'] and set(e.court.s['allegation_dispositions'])=={'A01','A02'},'prior issue order must not end C01/A03')
                if st==phase and what=='A03':
                    require(e.court.s['verdict'] is None and e.court.live_counts()==['C01'] and not e.court.live_allegations(),'separate arming order reopened or ended the base charge')
                if st==phase:
                    e.state.save();e=create()
            e.assert_complete()
            ledger=Journal(journal_path);d=world.execution_completion(e.state.d,ledger.entries);raw=e.court.s
            require(ledger.verify() and d['complete'] and d['visited_rounds']==[1,2,3,4] and d['visited_stages']==seen,'unverified rounds')
            require(sum(ev['kind']=='verdict' for ev in ledger.entries)==1,'extra verdict')
            any_skipped=d.get('unreached_due_to_lawful_termination',[])
            if what=='C01':
                require(raw['verdict']=={'C01':'court_acquittal'} and raw['allegation_dispositions']['A03']=='no_base_conviction','wrong dispositive order')
                require(seen==expected[:expected.index(phase)+1] and any_skipped==expected[len(seen):] and not raw['votes'] and not raw['ballot_inputs'],'fabricated stage or ballot after court order')
                require(raw['court_termination']['record_sha256']==raw['closures'][phase]['sha256'],'terminal record hash changed')
                require(not e.court.allowed('R_JUDGE') and not e.court.allowed('R_DEFENSE'),'terminal case allows substantive conduct')
                # A saved all-count record missing the fourth-round entry must not verify.
                forged=copy.deepcopy(e.state.d);altered=forged['case_extension']['court_state']['events']
                altered[:]=[v for v in altered if not(v['kind']=='stage_entered' and v['data']['stage_id']==phase)]
                require(not world.execution_completion(forged,ledger.entries)['complete'],'missing last-round entry accepted')
            else:
                require(seen==expected and not any_skipped and raw['allegation_dispositions']['A03']=='not_true_by_court','partial order did not survive')
                require(len(raw['ballot_inputs'])==len(e.court.jurors)>0 and all(set(b['votes'])=={'C01'} and b['allegations']=={} for b in raw['ballot_inputs'].values()),'jury revoted on disposed allegation')
            result.append({'stage':phase,'target':what,'visited_rounds':d['visited_rounds'],'visited_stages':len(seen),'skipped_stages':any_skipped,'ballots':len(raw['ballot_inputs']),'resume_checked':True,'public_action_path':True})
    return {'case':'027','status':'passed','provider_calls':0,'tests':result}
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--runtime',type=Path,required=True);a=p.parse_args()
    print(json.dumps(run(a.runtime.resolve()),ensure_ascii=False))
