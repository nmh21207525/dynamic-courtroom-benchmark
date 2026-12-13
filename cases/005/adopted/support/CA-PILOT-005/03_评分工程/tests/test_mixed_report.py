import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mixed_scoring import PROTOCOL
from mixed_scoring.report import write_run_report,write_matrix_report


def sample(run='gpt_r1',case='005'):
    items=[{'id':'M01','title':'行为','maximum':2,'applicable':True},
           {'id':'Q01','title':'论证','maximum':2,'applicable':True},
           {'id':'Q02','title':'条件项','maximum':2,'applicable':False,'applicability_reason':'预设条件未触发'}]
    scores={}
    for g,value in [('gpt',1),('seed',2)]:
        rows=[{'id':'M01','source':'script','grader':'script','status':'scored','score':2},
              {'id':'Q01','source':'model','grader':g,'status':'scored','score':value},
              {'id':'Q02','source':'model','grader':g,'status':'not_applicable','score':None}]
        scores[g]={'status':'completed','points':2+value,'maximum':4,'percent':100*(2+value)/4,'items':rows}
    return {'protocol':PROTOCOL,'case_id':case,'run_id':run,'items':items,
            'mapping':{'script_ids':['M01'],'model_ids':['Q01','Q02']},'scores':scores,
            'model_ratings':{'gpt':{'source_kind':'full_review_projection'},'seed':{'source_kind':'model_subset_review'}},
            'provenance':{'test':True},'warnings':[]}


class MixedReportTests(unittest.TestCase):
    def run_report(self,d,out='x'):
        p=Path(self.temp.name)/out
        return write_run_report(p,d),p
    def setUp(self):self.temp=tempfile.TemporaryDirectory()
    def tearDown(self):self.temp.cleanup()
    def test_two_scores_same_denominator_no_doublecount(self):
        s,p=self.run_report(sample())
        self.assertEqual(s['scores']['gpt']['percent'],75)
        self.assertEqual(s['scores']['seed']['percent'],100)
        self.assertEqual(s['scores']['gpt']['maximum'],4)
        self.assertEqual(s['scores']['gpt']['na_items'],['Q02'])
        text=(p/'report.html').read_text()
        self.assertIn('从已完成的全量评审提取',text)
        self.assertIn('预设条件未触发',text)
    def test_missing_applicable_is_pending_not_zero(self):
        d=sample();d['scores']['gpt']['items'].pop(1)
        s,_=self.run_report(d)
        self.assertIsNone(s['scores']['gpt']['percent'])
        self.assertEqual(s['scores']['gpt']['maximum'],4)
        self.assertEqual(s['scores']['seed']['percent'],100)
    def test_duplicate_applicable_is_pending(self):
        d=sample();d['scores']['gpt']['items'].append(copy.deepcopy(d['scores']['gpt']['items'][1]))
        s,_=self.run_report(d)
        self.assertIsNone(s['scores']['gpt']['percent'])
    def test_partition_overlap_rejected(self):
        d=sample();d['mapping']['script_ids'].append('Q01')
        with self.assertRaises(ValueError):self.run_report(d)
    def test_wrong_model_source_rejected(self):
        d=sample();d['scores']['gpt']['items'][1]['grader']='seed'
        s,_=self.run_report(d)
        self.assertIsNone(s['scores']['gpt']['percent'])
    def test_mismatched_summary_not_accepted(self):
        d=sample();d['scores']['gpt']['percent']=99
        s,_=self.run_report(d)
        self.assertIsNone(s['scores']['gpt']['percent'])
    def test_common_script_scores_must_match(self):
        d=sample();d['scores']['seed']['items'][0]['score']=1
        d['scores']['seed'].update(points=3,percent=75)
        s,_=self.run_report(d)
        self.assertTrue(all(x['percent'] is None for x in s['scores'].values()))
    def test_html_escaped(self):
        d=sample();d['items'][0]['title']='<script>alert(1)</script>'
        _,p=self.run_report(d)
        self.assertNotIn('<script>',(p/'report.html').read_text())
    def test_formal_means_exclude_calibration(self):
        s1,p1=self.run_report(sample('gpt_r1'),'gpt1')
        s2,p2=self.run_report(sample('gpt_r2'),'gpt2')
        sc,pc=self.run_report(sample('calibration_reference'),'ref')
        result=write_matrix_report(Path(self.temp.name),[s1,s2,sc])
        self.assertEqual(len(result['formal_means']),1)
        self.assertEqual(result['formal_means'][0]['formal_runs'],2)
        self.assertEqual(result['formal_means'][0]['gpt_combined_mean'],75)
        self.assertEqual(result['rows'][0]['report'],'gpt1/report.html')
    def test_only_one_repeat_has_no_mean(self):
        s,_=self.run_report(sample())
        result=write_matrix_report(Path(self.temp.name),[s])
        self.assertIsNone(result['formal_means'][0]['gpt_combined_mean'])
    def test_duplicate_matrix_runs_rejected(self):
        s,_=self.run_report(sample())
        with self.assertRaises(ValueError):write_matrix_report(Path(self.temp.name),[s,s])
    def test_old_protocol_rejected(self):
        d=sample();d['protocol']='full-rubric-triple-v1'
        with self.assertRaises(ValueError):self.run_report(d)


if __name__=='__main__':unittest.main()
