import contextlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parent))
from tools.refresh_fixed_round_status import refresh, RUNS
from engine.engine import Engine, RunState, scripted_policy, scripted_window_policy
from engine.journal import Journal
from engine.world import World


class StatusFixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.case = self.root / '006_Wilson'
        (self.root / 'engine').symlink_to(ROOT / 'engine', target_is_directory=True)
        for sub in ('world', 'legal_corpus', 'rubric'):
            shutil.copytree(ROOT / '006_Wilson' / sub, self.case / sub)
        fixture = self.root / 'fixture'
        world = World(self.case / 'world')
        engine = Engine(world, RunState(fixture / 'state.json'), Journal(fixture / 'author_events.jsonl'), mock=True)
        engine.defense_action = lambda: scripted_policy(engine, 'weak')
        engine.window_policy = lambda target: scripted_window_policy(engine, 'weak', target)
        for _ in range(500):
            if engine.state.d['stage'] == 'done':
                break
            engine.step()
        engine.assert_complete()
        completion = engine.completion_details()
        for name in RUNS:
            run = self.case / 'runs' / name
            shutil.copytree(fixture, run)
            (run / 'scores').mkdir()
            (run / 'summary.json').write_text(json.dumps({'status': 'completed', 'mock': True,
                'procedure_completion': completion, 'execution_protocol': 'fixed-three-round-v1'}))
            (run / 'scores/summary.json').write_text(json.dumps({'scripted_status': 'completed',
                'scripted_pct': 12.0, 'execution_completion': completion, 'quality_status': 'pending'}))
            (run / 'scores/grader_seed.json').write_text(json.dumps({'status': 'pending',
                'validation_issues': [{'id': 'Q01', 'reason': '引用编号不存在'}]}))
            (run / 'scores/grader_gpt.json').write_text(json.dumps({'status': 'completed'}))
        (self.case / 'freeze.json').write_text(json.dumps({'calibration_status': 'warning'}))

    def snapshot(self):
        return {str(p.relative_to(self.case)): p.read_bytes() for p in self.case.rglob('*') if p.is_file()
                and ('scores' in p.parts or p.name in ('freeze.json','state.json','author_events.jsonl'))}

    def test_repairs_only_alias_and_report_no_calls_then_idempotent(self):
        before = self.snapshot()
        with patch('engine.llm.scorer', side_effect=AssertionError('NO API')), \
             patch('engine.run.run_one', side_effect=AssertionError('NO COURTS')), \
             contextlib.redirect_stdout(io.StringIO()):
            result = refresh(self.root)
            again = refresh(self.root)
        self.assertEqual(result['summary_aliases_added'], 6)
        self.assertEqual(again['summary_aliases_added'], 0)
        self.assertEqual(self.snapshot(), before)
        for row in result['runs']:
            self.assertEqual(row['visited_rounds'], [1, 2, 3])
            self.assertEqual(list(row['pending_graders']), ['seed'])
        self.assertIn('三轮及全部必经阶段已完成', (self.case/'report.html').read_text())

    def test_last_run_mismatch_prevents_all_summary_writes(self):
        before = {name: (self.case/'runs'/name/'summary.json').read_bytes() for name in RUNS}
        path = self.case/'runs'/RUNS[-1]/'state.json'
        state = json.loads(path.read_text())
        state['completed_stages'].pop()
        path.write_text(json.dumps(state))
        with self.assertRaisesRegex(RuntimeError, '未完成固定三轮'):
            refresh(self.root)
        self.assertEqual(before, {name: (self.case/'runs'/name/'summary.json').read_bytes() for name in RUNS})

    def test_corrupt_chain_rejected(self):
        path = self.case/'runs'/RUNS[0]/'author_events.jsonl'
        data = path.read_text()
        path.write_text(data.replace('stage_entered', 'corrupt_kind', 1))
        with self.assertRaisesRegex(RuntimeError, '哈希校验失败'):
            refresh(self.root)

if __name__ == '__main__':
    unittest.main()
