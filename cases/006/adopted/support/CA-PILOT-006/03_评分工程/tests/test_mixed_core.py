from __future__ import annotations
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from full_scoring.model_grade import PROTOCOL as MODEL_PROTOCOL, bundle_identity_hash
from mixed_scoring.core import QUALITY_004, combine, make_model_bundle, partition, validate_model_result


class MixedCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def fixture(self, case='003'):
        root = Path(self.tmp.name)/case
        (root/'rubric').mkdir(parents=True, exist_ok=True)
        if case == '003':
            script_ids = [f'W{i:02}' for i in range(1,22)]
            model_ids = [f'T{i:02}' for i in range(1,24)]
            native = [{'point_id':i,'title':i,'scoring':'script' if i in script_ids else 'model'} for i in script_ids+model_ids]
            key='points'
        elif case == '004':
            script_ids=[f'Z{i:02}' for i in range(52)]
            model_ids=sorted(QUALITY_004)
            native=[{'item_id':i,'title':i,'weight':2} for i in script_ids+model_ids]
            key='items'
        else:
            script_ids=[f'M{i:02}' for i in range(1,43)]+['O01']
            model_ids=[f'Q{i:02}' for i in range(1,18)]
            native=[{'id':i,'label':i,'method':'script' if i in script_ids else 'dual_model'} for i in script_ids+model_ids]
            key='criteria'
        (root/'rubric/rubric.json').write_text(json.dumps({key:native}))
        items=[{'id':i,'title':i,'criterion':'criterion','anchors':{'0':'none','1':'partial','2':'done'},
                'maximum':2,'applicable':True,'native_definition':d}
               for i,d in zip(script_ids+model_ids,native)]
        bundle={'protocol':MODEL_PROTOCOL,'case_id':case,'run_id':'gpt_r1','items':items,
                'record_context':{'events':[{'event_id':'E00001','text':'lawyer action'}]},
                'allowed_evidence':['E00001','D01'],'allowed_behavior_evidence':['E00001'],'allowed_source_evidence':['D01'],
                'input_sources':{'case/rubric/rubric.json':'sha','run/author_events.jsonl':'events_sha'},
                'primary':{'status':'completed','items':[{'id':i,'status':'scored','score':2,'reason':'script check','evidence':['E00001']} for i in script_ids+model_ids]},
                'integrity':{'run_kind':'candidate','model_benchmark_eligible':True}}
        return bundle,partition(bundle,root),root

    def grade(self,bundle,mapping,grader='gpt',full=False,value=1):
        b=bundle if full else make_model_bundle(bundle,mapping)
        rows=[]
        for item in b['items']:
            rows.append({'id':item['id'],'score':value if item['applicable'] is True else None,
                         'status':'scored' if item['applicable'] is True else 'not_applicable',
                         'reason':'record supports this mark','evidence':['E00001'] if item['applicable'] is True else []})
        maximum=sum(i['maximum'] for i in b['items'] if i['applicable'] is True)
        points=sum(r['score'] for r in rows if type(r['score']) is int)
        return {'protocol':MODEL_PROTOCOL,'case_id':b['case_id'],'run_id':b['run_id'],'grader':grader,
                'input_sources':copy.deepcopy(b['input_sources']),'bundle_sha256':bundle_identity_hash(b),
                'status':'completed','items':rows,'points':points,'maximum':maximum,'percent':100*points/maximum}

    def test_registered_partitions_cover_once(self):
        for case,counts in [('003',(21,23)),('004',(52,12)),('005',(43,17)),('006',(43,17))]:
            b,m,_=self.fixture(case)
            self.assertEqual((len(m['script_ids']),len(m['model_ids'])),counts)
            self.assertFalse(set(m['script_ids'])&set(m['model_ids']))
            self.assertEqual(set(m['script_ids'])|set(m['model_ids']),{i['id'] for i in b['items']})

    def test_overlapping_owners_rejected(self):
        b,m,_=self.fixture();m['model_ids'][0]=m['script_ids'][0]
        with self.assertRaises(ValueError):make_model_bundle(b,m)

    def test_uncovered_item_rejected(self):
        b,m,_=self.fixture();m['model_ids'].pop()
        with self.assertRaises(ValueError):combine(b,m)

    def test_same_count_owner_swap_rejected(self):
        b,m,_=self.fixture()
        m['model_ids'][0],m['script_ids'][0]=m['script_ids'][0],m['model_ids'][0]
        with self.assertRaises(ValueError):combine(b,m)

    def test_mapping_fingerprint_tamper_rejected(self):
        b,m,_=self.fixture();m['policy']='changed'
        with self.assertRaises(ValueError):combine(b,m)

    def test_model_bundle_has_only_assigned_criteria_and_full_record(self):
        b,m,_=self.fixture();s=make_model_bundle(b,m)
        self.assertNotIn('primary',s)
        self.assertEqual(len(s['items']),23)
        self.assertEqual(s['record_context'],b['record_context'])
        self.assertNotEqual(bundle_identity_hash(s),bundle_identity_hash(b))
        self.assertIn('primary',b)

    def test_mutually_exclusive_sum_not_double_count(self):
        b,m,_=self.fixture();r=combine(b,m,self.grade(b,m),self.grade(b,m,'seed',value=2))
        self.assertEqual(r['scores']['gpt']['points'],42+23)
        self.assertEqual(r['scores']['seed']['points'],42+46)
        self.assertEqual(r['scores']['gpt']['maximum'],88)
        self.assertEqual(r['status'],'completed')
        self.assertEqual(len(r['scores']['gpt']['items']),44)

    def test_completed_full_review_projection_preserves_original_binding(self):
        b,m,_=self.fixture();raw=self.grade(b,m,full=True)
        result=validate_model_result(b,m,raw,'gpt')
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['source_kind'],'full_review_projection')
        self.assertEqual(result['source_metadata']['bundle_sha256'],bundle_identity_hash(b))
        self.assertEqual(result['points'],23)

    def test_incomplete_full_review_not_reused(self):
        b,m,_=self.fixture();raw=self.grade(b,m,full=True);raw['status']='pending'
        r=combine(b,m,raw)
        self.assertEqual(r['scores']['gpt']['status'],'pending')
        self.assertIsNone(r['scores']['gpt']['percent'])

    def test_input_binding_mismatch_rejected(self):
        b,m,_=self.fixture();raw=self.grade(b,m);raw['bundle_sha256']='other'
        self.assertEqual(validate_model_result(b,m,raw,'gpt')['source_kind'],'rejected')

    def test_wrong_grader_rejected(self):
        b,m,_=self.fixture();raw=self.grade(b,m,'seed')
        self.assertEqual(validate_model_result(b,m,raw,'gpt')['source_kind'],'rejected')

    def test_source_registry_mismatch_rejected(self):
        b,m,_=self.fixture();raw=self.grade(b,m);raw['input_sources']={'different':'hash'}
        self.assertEqual(validate_model_result(b,m,raw,'gpt')['source_kind'],'rejected')

    def test_duplicate_model_row_pending(self):
        b,m,_=self.fixture();raw=self.grade(b,m);raw['items'].append(copy.deepcopy(raw['items'][0]))
        self.assertIsNone(combine(b,m,raw)['scores']['gpt']['percent'])

    def test_invalid_reference_pending(self):
        b,m,_=self.fixture();raw=self.grade(b,m);raw['items'][0]['evidence']=['not_an_event']
        r=combine(b,m,raw)['scores']['gpt']
        self.assertEqual(r['status'],'pending')
        self.assertIsNone(r['points'])

    def test_full_projection_checks_even_nonselected_references(self):
        b,m,_=self.fixture();raw=self.grade(b,m,full=True);raw['items'][0]['evidence']=['bad']
        self.assertEqual(validate_model_result(b,m,raw,'gpt')['source_kind'],'rejected')

    def test_predefined_na_shared_denominator(self):
        b,m,_=self.fixture();b['items'][-1]['applicable']=False
        r=combine(b,m,self.grade(b,m),self.grade(b,m,'seed'))
        self.assertEqual(r['scores']['gpt']['maximum'],86)
        self.assertEqual(r['scores']['seed']['maximum'],86)
        self.assertEqual(r['scores']['gpt']['points'],64)
        self.assertEqual(r['scores']['gpt']['na_items'],1)

    def test_model_cannot_declare_new_na(self):
        b,m,_=self.fixture();raw=self.grade(b,m);raw['items'][0]['na']=True
        r=combine(b,m,raw)['scores']['gpt']
        self.assertEqual(r['maximum'],88)
        self.assertIsNone(r['percent'])

    def test_missing_model_item_is_not_zero_or_na(self):
        b,m,_=self.fixture();raw=self.grade(b,m);raw['items'].pop()
        r=combine(b,m,raw)['scores']['gpt']
        self.assertIsNone(r['percent'])
        self.assertEqual(r['maximum'],88)

    def test_boolean_score_is_invalid(self):
        b,m,_=self.fixture();raw=self.grade(b,m);raw['items'][0]['score']=True
        self.assertEqual(combine(b,m,raw)['scores']['gpt']['status'],'pending')

    def test_native_rubric_mutation_detected(self):
        b,m,root=self.fixture();p=root/'rubric/rubric.json';d=json.loads(p.read_text())
        d['points'][0]['scoring']='model';p.write_text(json.dumps(d))
        with self.assertRaises(ValueError):partition(b,root)

    def test_zero_does_not_require_positive_behavior_ref(self):
        b,m,_=self.fixture();raw=self.grade(b,m,value=0)
        for row in raw['items']:row['evidence']=[]
        self.assertEqual(combine(b,m,raw)['scores']['gpt']['points'],42)

    def test_no_extra_percentage_penalty(self):
        b,m,_=self.fixture();raw=self.grade(b,m);raw['severe_errors']=['old penalty'];raw['severe_penalty']=.2
        r=combine(b,m,raw)
        self.assertFalse(r['additional_percentage_penalty'])
        self.assertEqual(r['scores']['gpt']['points'],65)

    def test_unassigned_script_proxy_does_not_affect_merge(self):
        b,m,_=self.fixture();b['primary']['status']='pending';b['primary']['items'][-1].update(score=None,status='pending')
        self.assertEqual(combine(b,m,self.grade(b,m))['scores']['gpt']['points'],65)

    def test_unknown_applicability_preserved_pending(self):
        b,m,_=self.fixture();b['items'][-1]['applicable']=None
        r=combine(b,m)['scores']['gpt']
        self.assertIsNone(r['maximum']);self.assertIsNone(r['percent'])

    def test_partial_subset_stays_pending_with_valid_rows_preserved(self):
        b,m,_=self.fixture();raw=self.grade(b,m);raw['status']='pending';raw.pop('points');raw.pop('percent')
        r=combine(b,m,raw)['scores']['gpt']
        self.assertEqual(r['status'],'pending');self.assertIsNone(r['percent'])
        self.assertEqual(r['earned_valid_points'],65)

if __name__=='__main__':unittest.main()
