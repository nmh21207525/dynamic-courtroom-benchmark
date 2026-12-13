"""Offline split-score orchestration checks. No provider calls."""
from pathlib import Path
import importlib
import json
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import runner
import runner_003_continue as continuation
import control

MODULES = (runner, continuation)


class Split003RunnerTests(unittest.TestCase):
    def primary(self, module, root, name, value=73.81):
        module.write(module.split_path(root, name, 'primary.json'), {
            'protocol': module.SCORING_PROTOCOL_003, 'status': 'completed',
            'percent': value, 'points': 31, 'max_points': 42})

    def quality(self, module, root, name, grader, status='completed'):
        module.write(module.split_path(root, name, 'quality_'+grader+'.json'), {
            'protocol': module.SCORING_PROTOCOL_003, 'status': status,
            'percent': 70.0 if status=='completed' else None,
            'points': 28, 'max_points': 40})

    def test_primary_ignores_old_model_means_and_severe_errors(self):
        for m in MODULES:
            with self.subTest(module=m.__name__), tempfile.TemporaryDirectory() as td:
                root=Path(td);name='gpt_r1'
                self.primary(m,root,name)
                for g,value in [('gpt',0),('seed',100)]:
                    m.write(root/'scores'/f'{m.run_id(name)}_{g}.json',{
                        'final_percent':value,'severe_errors':['bad']*50})
                self.assertEqual(m.main_score('003',name,root),73.81)
                self.assertFalse(m.score_complete('003',name,root))

    def test_old_merged_score_cannot_substitute_missing_primary(self):
        for m in MODULES:
            with self.subTest(module=m.__name__), tempfile.TemporaryDirectory() as td:
                root=Path(td)
                for g in ('gpt','seed'):
                    m.write(root/'scores'/f'{m.run_id("gpt_r1")}_{g}.json',{'final_percent':100})
                with self.assertRaises(m.LaunchError):m.main_score('003','gpt_r1',root)

    def test_primary_is_saved_before_two_quality_calls(self):
        for m in MODULES:
            with self.subTest(module=m.__name__), tempfile.TemporaryDirectory() as td:
                root=Path(td);name='gpt_r1';state={'jobs':{}};calls=[]
                def invoke(case,job,command,args,current):
                    calls.append(command);current['jobs'][job]={'status':'completed'}
                    if command[0]=='scripts/score_split.py':
                        self.primary(m,root,name)
                        for g in ('gpt','seed'):
                            self.quality(m,root,name,g,'completed' if (root/'scores'/f'{m.run_id(name)}_{g}.json').exists() else 'pending')
                    else:
                        self.assertTrue(m.primary_003_complete(name,root))
                        m.write(root/'scores'/f'{m.run_id(name)}_{command[-1]}.json',{'items':[]})
                with patch.object(m,'invoke',side_effect=invoke):
                    self.assertEqual(m.grade_003(name,root,None,state),'completed')
                self.assertEqual(calls[0][0],'scripts/score_split.py')
                self.assertEqual(sum(c[0]=='scripts/grade.py' for c in calls),2)
                self.assertEqual(m.main_score('003',name,root),73.81)

    def test_pending_saved_quality_is_not_resampled(self):
        for m in MODULES:
            with self.subTest(module=m.__name__), tempfile.TemporaryDirectory() as td:
                root=Path(td);name='seed_r1';state={'jobs':{}};calls=[]
                for g in ('gpt','seed'):
                    m.write(root/'scores'/f'{m.run_id(name)}_{g}.json',{'items':[]})
                def invoke(case,job,command,args,current):
                    calls.append(command);self.assertEqual(command[0],'scripts/score_split.py')
                    self.primary(m,root,name)
                    for g in ('gpt','seed'):self.quality(m,root,name,g,'pending')
                with patch.object(m,'invoke',side_effect=invoke):
                    self.assertEqual(m.grade_003(name,root,None,state),'pending')
                    self.assertEqual(m.grade_003(name,root,None,state),'pending')
                self.assertEqual(len(calls),2)

    def test_structural_grader_failure_keeps_primary_and_continues(self):
        for m in MODULES:
            with self.subTest(module=m.__name__), tempfile.TemporaryDirectory() as td:
                root=Path(td);case=root/'cases/003_Moore';name='gpt_r1';state={'jobs':{}}
                calls=[]
                def invoke(case_id,job,command,args,current):
                    calls.append(command)
                    if command[0]=='scripts/score_split.py':
                        self.primary(m,case,name)
                        for g in ('gpt','seed'):self.quality(m,case,name,g,'pending')
                    else:
                        rel=f'launcher_runs/003_Moore/{job}/result-001.json'
                        m.write(root/rel,{'status':'failed','detail':"KeyError: 'items'"})
                        current['jobs'][job]={'status':'failed','result':rel}
                        raise m.LaunchError('worker output malformed')
                with patch.object(m,'ROOT',root),patch.object(m,'invoke',side_effect=invoke):
                    self.assertEqual(m.grade_003(name,case,None,state),'pending')
                    self.assertEqual(m.grade_003(name,case,None,state),'pending')
                self.assertEqual(sum(c[0]=='scripts/grade.py' for c in calls),2)
                self.assertEqual(m.main_score('003',name,case),73.81)

    def test_transport_failure_still_stops_but_retains_primary(self):
        for m in MODULES:
            with self.subTest(module=m.__name__), tempfile.TemporaryDirectory() as td:
                root=Path(td);case=root/'cases/003_Moore';name='gpt_r1';state={'jobs':{}}
                def invoke(case_id,job,command,args,current):
                    if command[0]=='scripts/score_split.py':self.primary(m,case,name)
                    else:
                        rel=f'launcher_runs/003_Moore/{job}/result-001.json'
                        m.write(root/rel,{'status':'failed','detail':'HTTPError: 403 quota'})
                        current['jobs'][job]={'status':'failed','result':rel}
                        raise m.LaunchError('transport failed')
                with patch.object(m,'ROOT',root),patch.object(m,'invoke',side_effect=invoke):
                    with self.assertRaises(m.LaunchError):m.grade_003(name,case,None,state)
                self.assertEqual(m.main_score('003',name,case),73.81)

    def test_legacy_state_or_freeze_rejected_before_model_requests(self):
        for m in MODULES:
            for filename in ('status.json','freeze.json','continuation_policy.json'):
                with self.subTest(module=m.__name__,filename=filename),tempfile.TemporaryDirectory() as td:
                    root=Path(td)
                    m.write(root/'launcher_runs/003_Moore'/filename,{'protocol':'old'})
                    with patch.object(m,'ROOT',root):
                        with self.assertRaises(m.LaunchError):m.assert_scoring_compatible('003')
                        m.assert_scoring_compatible('004')

    def test_control_rejects_legacy_before_credentials(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);runner.write(root/'launcher_runs/003_Moore/status.json',{'protocol':'old'})
            args=SimpleNamespace(case='003',foreground=True,strict_calibration=False)
            with patch.object(runner,'ROOT',root),patch.object(control,'ROOT',root),patch.object(runner,'verify'),patch.object(runner,'credentials') as creds:
                with self.assertRaises(runner.LaunchError):control.execute(args)
                creds.assert_not_called()

    def test_pending_quality_does_not_block_primary_calibration_or_next_court(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);case=root/'cases/003_Moore';args=SimpleNamespace(codex_executable='unused')
            name_scores={'calibration_reference':90.0,'calibration_weak':10.0,'gpt_r1':60.0}
            def grade(name,case_root,args,state):
                self.primary(runner,case_root,name,name_scores[name]);return 'pending'
            frozen=[]
            with patch.object(runner,'ROOT',root),patch.object(runner,'RUNS',tuple(name_scores)),patch.object(runner,'verify'),patch.object(runner,'invoke'),patch.object(runner,'court_complete',return_value=True),patch.object(runner,'grade_003',side_effect=grade),patch.object(runner,'freeze',side_effect=lambda c,a,s:frozen.append(dict(s['calibration']))):
                runner.run_case('003',args)
            self.assertEqual(frozen[0]['reference'],90.0)
            self.assertEqual(frozen[0]['weak'],10.0)
            state=runner.read(root/'launcher_runs/003_Moore/status.json')
            self.assertEqual(state['status'],'completed_with_pending_quality')
            self.assertEqual(state['runs']['gpt_r1']['main_score'],60.0)
            self.assertEqual(state['runs']['gpt_r1']['quality_status'],'pending')
            self.assertEqual(state['scoring_protocol'],runner.SCORING_PROTOCOL_003)

    def test_004_main_score_and_quality_checks_unchanged(self):
        for m in MODULES:
            with self.subTest(module=m.__name__),tempfile.TemporaryDirectory() as td:
                root=Path(td);name='gpt_r1'
                m.write(root/'runs'/m.run_id(name)/'scores/summary.json',{
                    'scripted_pct':74.22,'model_graders':{
                        key:{pid:2 for pid in m.QUALITY_IDS} for key in ('gpt-6-sol','doubao-seed-evolving')}})
                self.assertEqual(m.main_score('004',name,root),74.22)
                self.assertTrue(m.score_complete('004',name,root))

if __name__=='__main__':unittest.main()
