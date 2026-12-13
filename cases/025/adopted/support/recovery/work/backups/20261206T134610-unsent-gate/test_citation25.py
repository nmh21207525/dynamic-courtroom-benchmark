import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'launcher.zip'))
sys.path.insert(0, str(ROOT))
import citation25
import diagnose_citations as diagnosis
import recovery25 as recovery
from scoring import four_model as fm
from scoring.packing import pack_payload


class CitationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, cls.proof, cls.data, cls.behavior, cls.allowed = diagnosis.analyze()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=ROOT)
        self.base = Path(self.directory.name)
        (self.base / 'gpt').mkdir()
        (self.base / 'gpt/before.json').write_bytes(self.raw)
        (self.base / 'gpt/proof.json').write_text(json.dumps(self.proof))
        self.patch = patch.object(citation25, 'BASE', self.base)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.directory.cleanup()

    def test_actual_sixth_response_reproduces_six_invalid_items(self):
        self.assertEqual(len(self.proof['issues_reproduced_offline']), 6)
        self.assertIn('artifacts/C01_section_995_motion.md', self.proof['source_occurrences'])
        self.assertNotIn('artifacts/C01_section_995_motion.md', self.allowed)

    def test_citation_only_freezes_assessment_and_native_validator(self):
        snapshot = json.loads(self.raw)
        rows = [copy.deepcopy(row) for row in snapshot['attempts'][-1]['reply']['items'] if row['id'] in snapshot['pending_items']]
        reply = {'items': rows}
        accepted, issues = citation25.checked(fm._checked, reply, snapshot['pending_items'], self.behavior, self.allowed, recovery.RUN, 'gpt', 7)
        self.assertEqual(accepted, {})
        self.assertEqual(len(issues), 6)
        rows[0]['score'] = 0
        with self.assertRaisesRegex(ValueError, 'frozen assessment'):
            citation25.checked(fm._checked, reply, snapshot['pending_items'], self.behavior, self.allowed, recovery.RUN, 'gpt', 7)

    def test_original_prompts_are_byte_exact_and_missing_authority_blocks(self):
        packet = {'criteria': [], 'record': ['complete source']}
        self.assertEqual(citation25.render(packet, recovery.RUN, 'gpt', 6, citation25.canonical), citation25.canonical(packet))
        self.assertFalse(citation25.authorized(recovery.RUN, 'seed'))
        (self.base / 'gpt/before.json').write_bytes(self.raw + b' ')
        with self.assertRaisesRegex(ValueError, 'snapshot differs'):
            citation25.authorized(recovery.RUN, 'gpt')

    def test_manager_grade_gate_admits_only_bound_remaining_application(self):
        import adapter25
        citation25.install()
        plan = adapter25.cell_plan(recovery.CASE, 'gpt_r1', 'gpt')
        self.assertTrue(plan['dispatch'])
        self.assertEqual((plan['attempts_used'], plan['ceiling']), (6, 7))

    def test_new_complete_source_input_lossless_codec_fits(self):
        sys.path.insert(0, str(recovery.WORK / 'tools/repair_026_scores_v1.zip'))
        import codec26
        snapshot = json.loads(self.raw)
        packet = copy.deepcopy(self.data)
        packet.pop('reference_index', None)
        packet.pop('reference_index_usage', None)
        packet['criteria'] = [row for row in packet['criteria'] if row['id'] in snapshot['pending_items']]
        packet['case_specific_criteria'] = {key: value for key, value in packet['case_specific_criteria'].items() if key in snapshot['pending_items']}
        packet = pack_payload(packet)
        text = citation25.render(packet, recovery.RUN, 'gpt', 7, citation25.canonical)
        wire, metadata = codec26.encode(text, limit=1048576)
        self.assertEqual(codec26.dump(codec26.decode(wire)), text)
        self.assertTrue(codec26.fits(wire, 1048576))
        self.assertEqual(json.loads(text)['citation_repair']['snapshot_sha256'], hashlib.sha256(self.raw).hexdigest())


if __name__ == '__main__':
    unittest.main()
