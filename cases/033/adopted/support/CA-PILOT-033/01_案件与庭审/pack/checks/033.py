"""Offline integration tests for actual native CA-PILOT-033 rulings; no providers, no writes to the runtime."""
import argparse, contextlib, copy, json, sys, tempfile
from pathlib import Path

def main(runtime):
    sys.path.insert(0,str(runtime))
    from engine.case033.engine import KiddEngine
    from engine.case033.primitives import action
    from engine.engine import RunState
    from engine.journal import Journal
    from engine.world import World
    w=World(runtime/'CA-PILOT-033/world')
    stages=w.execution_policy['ordered_stages']
    assert len(stages)==29 and w.declared_rounds==4
    class FixtureBackend:
        is_test_double=True
        def json_call(self,system,prompt,schema,schema_name,*,role,tag):
            assert role==self.role and tag==self.tag and isinstance(json.loads(prompt),dict)
            return copy.deepcopy(self.fixture)
    class TestCourt(KiddEngine):
        def ask(self, role, tag, payload, schema, fixture):
            if role=='R_JUDGE' and tag=='rule_sufficiency':
                fixture=dict(decision='acquit',reason='Offline branch test: grant the requested motion on its frozen panel record.')
            if tag=='candidate_action':
                fixture=self.test_proposal()
            backend=self.judge if role=='R_JUDGE' else self.defense if role=='R_DEFENSE' else self.env
            backend.role,backend.tag,backend.fixture=role,tag,fixture
            return super().ask(role,tag,payload,schema,fixture)
        def test_proposal(self):
            live=self.live()
            if self.stage['kind'] in {'examination','ruling'} and self.panel and self.panel['prosecution_closure']:
                for cid in live:
                    if self.d['stage']==self.test_plan.get(cid) and not any(v['matter_id']==cid for v in self.c['sufficiency'].values()):
                        return action('move_sufficiency',cid,text='Request a separate decision for this indictment on this panel prosecution closure.')
            if self.d['stage'].endswith('_prosecution') and self.panel['prosecution_cursor']<len(self.prosecution_plan()):return action('pass')
            return action('advance')
    def runner(run, plan):
        def boot():
            j=Journal(run/'author_events.jsonl')
            assert j.verify()
            e=TestCourt(w,RunState(run/'state.json'),j,defense_backend=FixtureBackend(),env_backend=FixtureBackend(),judge_backend=FixtureBackend(),mock=False);e.test_plan=plan; e.configure_profile(None)
            return e
        e=boot();restored=False
        for step in range(500):
            if e.d['stage']=='done':break
            e.step()
            if not restored and ('C03' in e.c['dispositions'] or 'C01' in e.c['dispositions'] and not plan):
                e.state.save();head=e.journal.entries[-1]['hash']; snapshot=copy.deepcopy(e.c['dispositions']); del e
                e=boot(); assert e.journal.entries[-1]['hash']==head and e.c['dispositions']==snapshot
                restored=True
        assert restored and e.d['stage']=='done',e.d['stage']
        e.assert_complete(); assert e.d['flags']['injected_backend_fixture'] and any(cb['tag']=='candidate_action' and cb['mock'] is False for cb in e.c['callbacks']);e.state.save(); e=boot()
        summ=w.execution_completion(e.d,e.journal.entries)
        assert summ['complete'] and summ['visited_rounds']==[1,2,3,4] and e.journal.verify() and set(e.c['panels'])==set('1234')
        assert set(e.c['dispositions'])==set('C0'+str(i) for i in range(1,7))
        for cid in plan:assert e.c['dispositions'][cid]=='court_acquittal'
        votes=[v for v in e.journal.entries if v['kind']=='jury_vote']
        panels=e.c['panels']
        for row in e.journal.entries:
            if row['kind']=='block_disposition':
                assert 'ballot_closure' not in row['meta'] and row['meta'].get('ballot_closure_sha256')
            if row['kind']=='juror_receipt':
                view=row['meta']['view']
                assert 'votes' not in view and 'ballot_closure' not in view and 'public_dispositions' not in view
                for x in view['evidence']:
                    assert e.c['offers'][x['offer_id']]['panel_id']==view['panel_id']
                    assert set(x['matter_ids'])<=set(view['live_matters'])
        for v in votes:
            meta=v['meta'];view=meta['actual_input'];live=set(view['live_matters'])
            assert set(meta['decisions'])==live and not (live & set(plan))
            assert all(set(x['matter_ids'])<=live for k in ('evidence','arguments','instructions') for x in view[k])
        # Full acquittal in the first panel must not take away the other three trials.
        assert bool(panels['1']['votes']) == ('C01' not in plan)
        # Earlier panel does not share evidence with newly empanelled jurors automatically.
        three=[v['meta']['actual_input'] for v in votes if v['round']==3]
        if 'C03' in plan:
            assert len(three)==6 and all(v['live_matters']==['C04'] for v in three)
            frozen=panels['3']['prosecution_closure']['evidence']
            assert any(x['matter_ids']==['C03'] for x in frozen), 'expected an actually admitted C03-only offer, preserved in the Crown closure'
            assert not ({x['offer_id'] for x in frozen if x['matter_ids']==['C03']} &
                        {x['offer_id'] for v in three for x in v['evidence']})
        if {'C05','C06'}<=plan.keys():
            cut=plan['C06'];assert e.c['termination']['stage_id']==cut
            assert summ['visited_stages']==stages[:stages.index(cut)+1]
            assert summ['unreached_due_to_lawful_termination']==stages[stages.index(cut)+1:]
            assert not panels['4']['votes'] and not [v for v in votes if v['round']==4]
            original=e.journal.entries;mod=[v for v in original if v is not votes[0]]
            assert not w.execution_completion(e.d,mod)['complete'],'omitted earlier private receipt cannot still pass on court-only closure'
        else:
            assert len(summ['completed_stages'])==29 and not e.c['termination']
        return dict(native_stages=len(summ['completed_stages']),four_rounds=summ['visited_rounds'],cutoff=(summ.get('termination') or {}).get('stage_id'),scheduled_but_not_held=summ.get('unreached_due_to_lawful_termination',[]),court_acquittals=list(plan),jury_votes_by_panel=[len(p['votes']) for p in panels.values()],checkpoint_restored=True,interactive_with_injected_backend=True)
    with tempfile.TemporaryDirectory(prefix='033-native-branch-') as d:
        plans={'partial_final_ballot':{'C01':'r1_defense','C03':'r3_defense','C05':'r4_defense'},
               'terminal_last_panel_defense':{'C03':'r3_defense','C05':'r4_defense','C06':'r4_defense'},
               'terminal_last_panel_rulings':{'C01':'r1_defense','C05':'r4_defense','C06':'r4_rulings'}}
        print(json.dumps({'case_id':'033','status':'passed','provider_calls':0,
                          'branches':{k:runner(Path(d)/k,v) for k,v in plans.items()}}))

if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--runtime',type=Path,required=True)
    main(ap.parse_args().runtime.resolve())
