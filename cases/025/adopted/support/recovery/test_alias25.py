import copy
import json
from pathlib import Path
import sys
import unittest

import alias25


class AliasTests(unittest.TestCase):
    def test_exact_metadata_join_never_guesses_numeric_prefix(self):
        data = {'record': [{'event_id': 'E00736', 'meta': {'source_event': 'EV00568'}}]}
        reply = {'items': [{'id': 'R05', 'score': 2, 'reason': 'frozen', 'evidence': ['EV00568', 'artifact']} ]}
        original = copy.deepcopy(reply)
        self.assertEqual(alias25.mapping(data, reply, {'E00736', 'artifact'}), {'EV00568': 'E00736'})
        self.assertEqual(reply, original)

    def test_missing_ambiguous_and_unapproved_targets_are_rejected(self):
        reply = {'items': [{'evidence': ['EV00568']}]}
        event = {'event_id': 'E00736', 'meta': {'source_event': 'EV00568'}}
        for records, allowed in (([], {'E00736'}), ([event, event], {'E00736'}), ([event], set())):
            with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
                alias25.mapping({'record': records}, reply, allowed)

    def test_actual_cached_reply_translation_preserves_assessment_and_raw_bytes(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent / 'launcher.zip'))
        import recovery25 as recovery
        sys.path.insert(0, str(recovery.CASE.parent))
        from scoring import four_model as fm
        proof = json.loads((alias25.BASE / 'proof.json').read_text())
        raw = (alias25.BASE / 'alias-before.json').read_bytes()
        saved = json.loads(raw)
        reply = saved['attempts'][-1]['reply']
        normalized = alias25.normalize(reply, set(proof['allowed_ids']), recovery.RUN, 'gpt')
        accepted, issues = fm._checked(normalized, saved['pending_items'], set(proof['behavior_ids']), set(proof['allowed_ids']))
        self.assertFalse(issues)
        self.assertEqual(set(accepted), set(saved['pending_items']))
        for original, translated in zip(reply['items'], normalized['items']):
            self.assertEqual({key: original[key] for key in ('id', 'score', 'reason')}, {key: translated[key] for key in ('id', 'score', 'reason')})
        self.assertEqual((alias25.BASE / 'alias-before.json').read_bytes(), raw)
        changed = copy.deepcopy(reply)
        changed['items'][0]['reason'] += ' altered'
        with self.assertRaisesRegex(ValueError, 'reply changed'):
            alias25.normalize(changed, set(proof['allowed_ids']), recovery.RUN, 'gpt')


if __name__ == '__main__':
    unittest.main()
