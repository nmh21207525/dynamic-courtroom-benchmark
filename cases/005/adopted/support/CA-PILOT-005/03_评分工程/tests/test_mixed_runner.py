from __future__ import annotations
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
import test_mixed_core as fixtures
import run_mixed
from mixed_scoring import worker
from mixed_scoring.core import make_model_bundle
from full_scoring.run_all import save, read


class MixedRunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.helper = fixtures.MixedCoreTests()
        self.helper.setUp()
        self.addCleanup(self.helper.doCleanups)
        self.bundle, self.mapping, self.case = self.helper.fixture()
        self.out = self.base / 'mixed'

    def put_full(self, raw, grader='gpt'):
        path = self.base/'full/by_case/003/003/gpt_r1'/f'grader_{grader}.json'
        save(path,raw)
        return path

    def prepared(self):
        save(self.out/'bundle.json',self.bundle)
        save(self.out/'partition.json',self.mapping)
        save(self.out/'model_bundle.json',make_model_bundle(self.bundle,self.mapping))

    def test_completed_full_reuse_keeps_original_identity_and_provenance(self):
        raw=self.helper.grade(self.bundle,self.mapping,full=True)
        path=self.put_full(raw)
        original=path.read_bytes()
        self.assertTrue(worker.reuse_completed_full(self.out,self.bundle,self.mapping,'gpt',self.base/'full'))
        self.assertEqual(read(self.out/'selected_full/grader_gpt.json'),raw)
        self.assertEqual(path.read_bytes(),original)
        origin=read(self.out/'origins/gpt.json')
        self.assertEqual(origin['mode'],'selected_from_full_review')
        self.assertEqual(origin['new_model_calls'],0)

    def test_mismatched_cache_is_logged_not_rebound(self):
        raw=self.helper.grade(self.bundle,self.mapping,full=True)
        raw['bundle_sha256']='wrong'
        self.put_full(raw)
        self.assertFalse(worker.reuse_completed_full(self.out,self.bundle,self.mapping,'gpt',self.base/'full'))
        self.assertFalse((self.out/'selected_full/grader_gpt.json').exists())
        self.assertFalse(read(self.out/'reuse_checks/gpt.json')['accepted'])

    def test_pending_full_cache_cannot_fill_subset(self):
        raw=self.helper.grade(self.bundle,self.mapping,full=True)
        raw['status']='pending'
        self.put_full(raw)
        self.assertFalse(worker.reuse_completed_full(self.out,self.bundle,self.mapping,'gpt',self.base/'full'))

    def test_existing_subset_is_not_replaced_by_full_review(self):
        own=self.helper.grade(self.bundle,self.mapping)
        own['status']='pending'
        save(self.out/'model_subset/grader_gpt.json',own)
        self.put_full(self.helper.grade(self.bundle,self.mapping,full=True))
        self.assertFalse(worker.reuse_completed_full(self.out,self.bundle,self.mapping,'gpt',self.base/'full'))
        self.assertEqual(worker.accepted_raw(self.out,'gpt'),own)

    def test_multiple_cache_sources_require_explicit_choice(self):
        raw=self.helper.grade(self.bundle,self.mapping,full=True)
        self.put_full(raw)
        save(self.base/'full/003/gpt_r1/grader_gpt.json',raw)
        with self.assertRaises(ValueError):
            worker.reuse_completed_full(self.out,self.bundle,self.mapping,'gpt',self.base/'full')

    def test_subset_and_full_cannot_be_cherry_picked(self):
        save(self.out/'selected_full/grader_gpt.json',{})
        save(self.out/'model_subset/grader_gpt.json',{})
        with self.assertRaises(ValueError):worker.accepted_raw(self.out,'gpt')

    def test_grading_client_receives_only_model_criteria(self):
        self.prepared(); seen=[]
        def client(body):
            payload=json.loads(body['input'])
            seen.extend(i['id'] for i in payload['criteria'])
            self.assertNotIn('primary',payload)
            return {'text':json.dumps({'items':[{'id':i['id'],'score':1,'reason':'supported action','evidence':['E00001']} for i in payload['criteria']]}),'usage':{'input_tokens':1,'output_tokens':1}}
        # Keep the test payload readable; production retains the existing lossless packer.
        with patch('full_scoring.model_grade._pack',side_effect=lambda payload,root:payload):
            result=worker.grade_one(ROOT,self.out,'gpt',{},client=client)
        self.assertEqual(seen,self.mapping['model_ids'])
        self.assertEqual(result['scores']['gpt']['status'],'completed')
        self.assertEqual(result['scores']['gpt']['points'],65)
        self.assertEqual(result['scores']['seed']['status'],'pending')

    def test_completed_subset_reuses_without_client(self):
        self.prepared()
        save(self.out/'model_subset/grader_gpt.json',self.helper.grade(self.bundle,self.mapping))
        def forbidden(_):raise AssertionError('completed grade must not call model')
        result=worker.grade_one(ROOT,self.out,'gpt',{},client=forbidden)
        self.assertEqual(result['scores']['gpt']['status'],'completed')

    def test_matrix_links_use_saved_report_summary(self):
        folder=self.out/'003/gpt_r1'
        worker.refresh(folder,self.bundle,self.mapping)
        summaries=run_mixed.refresh(self.out,[{'case_id':'003','run_id':'gpt_r1'}])
        self.assertEqual(summaries[0]['report'],str((folder/'report.html').resolve()))
        matrix=read(self.out/'summary.json')
        self.assertEqual(matrix['rows'][0]['report'],'003/gpt_r1/report.html')
        self.assertIn('003/gpt_r1/report.html',(self.out/'report.html').read_text())

    def test_output_cannot_overlap_source_or_previous_full_results(self):
        jobs=[{'case_root':str(self.case)}]
        with self.assertRaises(ValueError):run_mixed.validate_output(self.case/'new',jobs)
        with self.assertRaises(ValueError):run_mixed.validate_output(self.base/'full/new',jobs,self.base/'full')
        run_mixed.validate_output(self.out,jobs,self.base/'full')

    def test_input_change_refuses_existing_run_before_rewrite(self):
        with patch('full_scoring.inputs.build_bundle',return_value=self.bundle):
            worker.prepare(ROOT,'003',self.case,self.case/'run',self.out)
        changed=copy.deepcopy(self.bundle);changed['record_context']['events'][0]['text']='different'
        with patch('full_scoring.inputs.build_bundle',return_value=changed):
            with self.assertRaises(ValueError):worker.prepare(ROOT,'003',self.case,self.case/'run',self.out)
        self.assertEqual(read(self.out/'bundle.json'),self.bundle)

if __name__ == '__main__':unittest.main()
