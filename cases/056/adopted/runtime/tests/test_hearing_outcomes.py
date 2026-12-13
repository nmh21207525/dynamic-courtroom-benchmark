import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from engine import registry
from engine.case043.engine import ExchangeEngine
from engine.case043.primitives import action
from engine.case_service_v1.trial import Trial, returned_source_ids
from engine.run import run_one


class HearingOutcomes(unittest.TestCase):
    def test_unchanged_reads_end_only_the_current_opportunity(self):
        trial=Trial.__new__(Trial)
        trial.c=Mock()
        trial.c.view.return_value={'allowed_actions':['read_document','read_law','request_discovery','object']}
        trial.history=[]
        trial.rejections=[]
        trial.sources=Mock(return_value={})
        def request(action,target):
            return {'action':action,'parameters_json':json.dumps({'target':target})}
        trial.ask=Mock(side_effect=[
            request('read_document','D'),request('read_law','L'),request('read_document','D'),
            request('read_document','D'),request('read_document','D'),request('object','OB'),
            request('read_document','D'),request('yield_turn',None),
            request('request_discovery','D'),request('request_discovery','D'),
        ])
        trial.call=Mock(side_effect=['old','law','old', 'old','updated','filed','updated', 'released','released'])
        trial.candidate_turn('opening')
        trial.candidate_turn('hearing')
        trial.candidate_turn('review')
        self.assertEqual([event.args[2]['opportunity'] for event in trial.c.emit.call_args_list],['opening','review'])
        self.assertEqual(trial.call.call_count,9)
        self.assertEqual(len(trial.history),9)
        self.assertEqual(trial.rejections,[])

    def test_invalid_actions_close_current_opportunity_and_resume_next(self):
        trial=Trial.__new__(Trial)
        trial.c=Mock()
        trial.c.view.return_value={'allowed_actions':['read_document']}
        trial.history=[]
        trial.rejections=[]
        trial.sources=Mock(return_value={})
        trial.ask=Mock(side_effect=[
            {'action':'read_document','parameters_json':'null'},
            {'action':'read_document','parameters_json':'[]'},
            {'action':'yield_turn','parameters_json':'{}'},
        ])
        trial.candidate_turn('opening')
        trial.candidate_turn('closing')
        self.assertEqual(len(trial.rejections),2)
        self.assertEqual([call.args[0] for call in trial.c.emit.call_args_list],
                         ['candidate_rejected','candidate_rejected','candidate_opportunity_closed'])
        self.assertEqual(trial.ask.call_count,3)

    def test_incomplete_qualified_source_is_withheld_with_replayable_receipt(self):
        from engine.case058.evidence_receipts import callback_indices, reader_key
        packet={'role_id':'W','knowledge':[{'fact_id':i} for i in ('A','B','C')],'continuation_groups':[['A','B']]}
        raw=['A','C']
        returned=returned_source_ids(packet,raw)
        self.assertEqual(returned,['C'])
        self.assertEqual(raw,['A','C'])
        readers,_=callback_indices([dict(role='W',tag='source_reader',context=packet,accepted_response={'fact_ids':raw})])
        self.assertEqual(readers[reader_key(packet,returned)],1)

    def test_043_rejected_window_is_consumed_and_empty_reader_advances(self):
        engine=Mock()
        engine.c={'windows':[{'actor':'R_PROSECUTOR','target_id':'X'}],
                  'arguments':{'X':{}},'offers':{'X':{}},'exams':{'E':{'fact_ids':[]}}}
        engine.d={'rejected':0,'actions':0}
        engine.world=SimpleNamespace(manifest={'budget':{'max_actions':10}})
        engine.window_policy.return_value=action('object','wrong')
        ExchangeEngine.process_window(engine)
        self.assertEqual(engine.d['rejected'],1)
        self.assertEqual(engine.c['windows'],[])
        engine.apply.assert_not_called()
        engine.panel={'prosecution_cursor':0,'defense_turn_due':False}
        engine.prosecution_plan.return_value=[{'role_id':'W','fact_ids':['F']}]
        engine.examine.return_value='E'
        self.assertTrue(ExchangeEngine.prosecution_step(engine))
        self.assertEqual(engine.panel,{'prosecution_cursor':1,'defense_turn_due':True})
        engine.offer.assert_not_called()

    def test_unanswered_scheduled_questions_complete_seven_public_cases(self):
        ask=Trial.ask
        def incomplete_reader(trial,role,tag,context,schema,fixture,feedback=None):
            if tag=='source_reader':
                fixture={'fact_ids':[]}
            return ask(trial,role,tag,context,schema,fixture,feedback)

        with tempfile.TemporaryDirectory() as temporary, patch.object(Trial,'ask',incomplete_reader):
            runs=[(case,'weak') for case in ('050','051','052','054','056','057','058')]+[('054','reference')]
            for case_id,profile in runs:
                with self.subTest(case=case_id,profile=profile):
                    folder=Path(temporary)/(case_id+'-'+profile)
                    with contextlib.redirect_stdout(io.StringIO()):
                        result=run_one(registry.resolve_case(case_id),folder,profile=profile,mock=True,seed=8)
                    self.assertEqual(result['status'],'completed')
                    court=json.loads((folder/'state.json').read_text())['case_extension']['court_state']
                    self.assertTrue(any(e['kind']=='scheduled_question_unanswered' for e in court['events']))
                    self.assertTrue(all(not row['fact_ids'] for row in court['exams'].values()))
                    self.assertFalse(court['offers'])
