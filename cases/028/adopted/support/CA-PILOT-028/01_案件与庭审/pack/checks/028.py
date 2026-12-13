"""Offline 028 terminal order branch test on the registered native court. No generated outcomes are formal scores."""
import argparse
import copy
import json
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

def demand(x, msg):
    if not x:
        raise AssertionError(msg)

def check(runtime):
    sys.path.insert(0,str(runtime))
    from engine.world import World
    from engine.engine import RunState,Engine
    from engine.journal import Journal
    from engine.case028.trial import Trial
    from engine.case028.court import JUDGE
    from engine.case026.primitives import digest
    world=World(runtime/'028_Bannon/world')
    expected=[r['stage_id'] for r in world.procedure]
    demand(len(expected)==14 and expected[-1]=='r4_verdict', 'unknown 028 schedule')
    def load(path):
        state=RunState(path/'state.json')
        j=Journal(path/'author_events.jsonl')
        demand(j.verify(),'broken checkpoint chain')
        e=Engine(world,state,j,defense_backend=None,env_backend=None,judge_backend=None,mock=True,seed=7)
        e.configure_profile('reference')
        return e
    ask=Trial.ask
    rejected=[]
    def detect(trial,role,tag,ctx,schema,fixture):
        if tag=='rule_rule29' and ctx['stage']=='r4_rule29':
            row=ctx['actual_request']; c=trial.c
            # Native permission as well as output schema must reject acquittal now.
            demand('acquit' not in schema['properties']['decision']['enum'],'nonfinal court authorized immediate acquittal')
            before=copy.deepcopy(c.s['sufficiency'][row['request_id']])
            try:
                c.act(c.session(JUDGE),dict(action='rule_rule29',target=row['request_id'],decision='acquit',
                      reason='Test the registered court decision window.',law_ids=['L_FRCP_29'],documents=[]))
            except ValueError as ex:
                demand('final ruling window' in str(ex),'premature acquittal rejected for wrong reason: '+str(ex))
                rejected.append(row['charge_id'])
            else:raise AssertionError('court accepted premature acquittal')
            demand(c.s['sufficiency'][row['request_id']]==before and c.live_counts()==['C01','C02'],'illegal order mutated counts')
        return ask(trial,role,tag,ctx,schema,fixture)
    result={}
    with tempfile.TemporaryDirectory(prefix='branch-028-') as td:
        root=Path(td);common=root/'prefix';common.mkdir()
        engine=load(common)
        with mock.patch.object(Trial,'ask',detect):
            for stage in expected[:-1]:
                demand(engine.court.stage['stage_id']==stage,'stage skipped')
                engine.step()
                demand(not engine.court.s['verdict'],'premature outcome before final fourth-round slot')
        engine.state.save()
        demand(sorted(rejected)==['C01','C02'],'must test both premature acquittals')
        gov=engine.court.s['closures']['government']
        needed={'C01','C02'}
        demand(all(r['decision']=='reserve' for r in engine.court.s['sufficiency'].values()),'test did not reserve both')
        for label,acquitted in [('court_only',needed),('partial',{'C01'}),('all_live',set())]:
            path=root/label;shutil.copytree(common,path);e=load(path)
            def branch(t,role,tag,ctx,schema,fixture):
                if tag=='rule_rule29':
                    demand(ctx['stage']=='r4_verdict','final verdict outside allowed stage')
                    demand(ctx['government_record']==gov,'different government record delivered to judge')
                    fixture=dict(fixture,decision='acquit' if ctx['actual_request']['charge_id'] in acquitted else 'deny')
                return ask(t,role,tag,ctx,schema,fixture)
            with mock.patch.object(Trial,'ask',branch):
                e.step()
            e.state.save()
            c=e.court;s=c.s;j=e.journal
            demand(e.state.d['completed_stages']==expected and j.verify(),'incomplete native stages/journal')
            e.assert_complete()
            completion=world.execution_completion(e.state.d,j.entries)
            demand(completion['complete'] and completion['visited_rounds']==[1,2,3,4],'four-round completion unverified')
            demand(s['closures']['government']==gov and gov['sha256']==digest({k:v for k,v in gov.items() if k!='sha256'}),'post-government material inserted')
            demand(set(s['dispositions'])==acquitted and all(s['verdict'][k]=='court_acquittal' for k in acquitted),'court disposition overwritten')
            live=needed-acquitted
            ballots=s['votes']
            demand(len(ballots)==(len(c.jurors) if live else 0),'extra or missing ballot')
            for ballot in ballots.values():
                v=ballot['input']['view']
                demand(set(ballot['ballot'])==live and {r['charge_id'] for r in v['charges']}==live and
                       all(r['charge_id'] in live for r in v['evidence']+v['arguments']) and
                       all(set(i['charge_ids'])<=live for i in v['instructions']), 'removed count was sent for decision')
            demand(sum(x['kind']=='verdict' for x in j.entries)==1 and sum(x['kind']=='court_terminated' for x in j.entries)==int(not live),'duplicate verdict')
            demand(sum(x['kind']=='jury_vote' for x in j.entries)==len(ballots),'inconsistent voting record')
            result[label]={'ballots':len(ballots),'submitted_counts':sorted(live),'decision_stage':c.stage['stage_id']}
        # Drive the production (mock=False; unscripted defense) terminal stage
        # with exact previously recorded fixture replies. The fourth-round judge
        # must not request a defense action, advance, or jury vote after closure.
        records=RunState(root/'court_only'/'state.json').d['case_extension']['model_requests']
        final=[r for r in records if r['tag']=='rule_rule29' and r['context']['stage']=='r4_verdict']
        demand(len(final)==2,'missing terminal input fixtures')
        class LocalReplies:
            is_test_double=True
            def __init__(self,rows):self.rows=copy.deepcopy(rows)
            def json_call(self,instructions,packed,schema,schema_name,*,role,tag):
                demand(self.rows,'unexpected post-closure model call')
                row=self.rows.pop(0)
                demand(row['role']==role and row['tag']==tag and row['context']==json.loads(packed)
                    and row['schema']==schema,'formal branch input differs from registered final ruling')
                return row['accepted_response']
        prod=root/'formal_path_fixture';shutil.copytree(common,prod)
        backend=LocalReplies(final);st=RunState(prod/'state.json')
        e=Engine(world,st,Journal(prod/'author_events.jsonl'),mock=False,
                 defense_backend=backend,env_backend=backend,judge_backend=backend,seed=7)
        e.configure_profile(None)
        e.step();e.assert_complete()
        demand(not backend.rows and not e.court.s['votes'] and st.d['stage']=='done' and
            st.d['flags'].get('injected_backend_fixture') is True and
            st.d['completed_stages']==expected,'interactive all-disposed route failed / counted test as real')
        result['interactive_terminal_fixture']={'decision_stage':e.court.stage['stage_id'],
             'provider_calls':0,'terminal_judicial_replies':2,'ballots':0,'defense_after_closure':0}
    return dict(case='028_Bannon',status='passed',rounds=4,stages=14,provider_calls=0,rejected_premature_acquittals=sorted(rejected),branches=result)
if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('--runtime',type=Path,required=True)
    print(json.dumps(check(a.parse_args().runtime.resolve())))
