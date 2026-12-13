"""Synthetic checks of original scoped incomplete-witness rules, without case files."""
import types
import unittest

from engine.case031.court import IndictmentCourt
from engine.case061.trial import scoped_reply
from engine.case_service_v1.trial import Trial


class PartialWitnessTests(unittest.TestCase):
    def test_case031_empty_scoped_answer_is_recorded_and_next_exam_can_continue(self):
        available = {'F_SYNTHETIC': {'fact_id': 'F_SYNTHETIC', 'doc_ids': ['D_SYNTHETIC']}}
        court = types.SimpleNamespace(
            pending=lambda: False, stage={'witnesses': ['R_SYNTHETIC']}, sid='synthetic-stage',
            rules={'defendant_roles': [], 'ordered_identification_return': []},
            s={'struck_facts': {}, 'identification_return': [], 'exams': {}},
            cite=lambda *args: None,
            access=types.SimpleNamespace(known_fact_ids=lambda role: list(available), facts=available,
                fact_view=lambda name: available[name], roles={'R_SYNTHETIC': {'personality': 'synthetic'}}),
            reader_provider=lambda packet: {'fact_ids': []})
        court.identifier = lambda *args: 'EX' + str(len(court.s['exams']) + 1)
        fields = {'fact_ids': ['F_SYNTHETIC'], 'reason': 'Synthetic scoped question.'}
        first = IndictmentCourt.examine(court, 'R_PROSECUTOR', 'R_SYNTHETIC', fields)
        self.assertTrue(first['no_answer'])
        self.assertEqual(court.s['exams']['EX1']['fact_ids'], [])
        court.reader_provider = lambda packet: {'fact_ids': ['F_SYNTHETIC']}
        second = IndictmentCourt.examine(court, 'R_PROSECUTOR', 'R_SYNTHETIC', fields)
        self.assertFalse(second['no_answer'])
        self.assertEqual(len(court.s['exams']), 2)

    def test_case061_does_not_invent_missing_qualification(self):
        court = types.SimpleNamespace(rules={'qualified_groups': [['F_BASE', 'F_QUALIFICATION']]})
        packet = {'knowledge': [{'fact_id': name} for name in ['F_BASE', 'F_QUALIFICATION', 'F_INDEPENDENT']]}
        self.assertEqual(scoped_reply(court, packet, {'fact_ids': ['F_BASE', 'F_INDEPENDENT']}),
                         {'fact_ids': ['F_INDEPENDENT']})

    def test_shared_trial_continues_after_empty_exam_without_fabricating_exhibit(self):
        calls = []
        trial = types.SimpleNamespace(c=types.SimpleNamespace(access=types.SimpleNamespace(
            facts={'F_SYNTHETIC': {'doc_ids': ['D_SYNTHETIC']}})))
        def call(*args, **kwargs):
            calls.append(args)
            return {'exam_id': 'EX1', 'facts': []}
        trial.call = call
        result = Trial.examine(trial, 'R_PROSECUTOR', 'R_SYNTHETIC', ['F_SYNTHETIC'],
                               'merits', 'C_SYNTHETIC', 'Synthetic question.')
        self.assertIsNone(result)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], 'examine')


if __name__ == '__main__':
    unittest.main()
