"""Case-transfer integrity and role/time metadata, without model calls."""
from pathlib import Path
import hashlib
import json
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine.world import World


class SourceDataTests(unittest.TestCase):
    def cases(self):
        for case in ("005_Williams", "006_Wilson"):
            yield ROOT / case

    def test_source_files_preserved(self):
        for case in self.cases():
            manifest = json.loads((case / "data_origin.json").read_text())
            for rel, expected in manifest["files"].items():
                with self.subTest(case=case.name, file=rel):
                    self.assertEqual(hashlib.sha256((case / rel).read_bytes()).hexdigest(), expected)

    def test_fact_document_role_links(self):
        for case in self.cases():
            w = World(case / "world")
            self.assertEqual(len(w.docs), 32)
            self.assertEqual(len(w.manifest["initial_documents"]), 9)
            for card in w.roles.values():
                self.assertTrue(set(card["fact_ids"]) <= set(w.facts))
            for doc in w.docs.values():
                self.assertTrue(set(doc["fact_ids"]) <= set(w.facts))
            for stage in w.procedure:
                self.assertTrue(set(stage["witnesses"]) <= set(w.roles))
                self.assertTrue(set(stage["release_documents"]) <= set(w.docs))

    def test_three_rounds_and_third_round_information(self):
        for case in self.cases():
            w = World(case / "world")
            self.assertEqual([r["round"] for r in w.timeline], [1, 2, 3])
            self.assertEqual({r["round"] for r in w.procedure}, {0, 1, 2, 3})
            self.assertEqual(w.procedure[-1]["stage_id"], "r3_verdict")
            third = [r for r in w.procedure if r["round"] == 3]
            self.assertTrue(any(r["release_documents"] for r in third))
            self.assertFalse(w.stage_has_released("D25", "r2_1118"))
            self.assertTrue(w.stage_has_released("D25", "r3_supplement"))

    def test_m06_opens_at_specific_stage_not_round_only(self):
        w = World(ROOT / "006_Wilson/world")
        self.assertEqual(w.docs["D22"]["gate"], "M06")
        self.assertFalse(w.stage_has_released("D22", "r1_ruling"))
        self.assertFalse(w.stage_has_released("D22", "r2_opening"))
        self.assertTrue(w.stage_has_released("D22", "r2_examination"))
        self.assertEqual(w.facts["A010"]["disclosure_gate"], "M06")
        self.assertTrue(all(f["disclosure_gate"] == "M06" for f in w.doc_facts("D22")))

    def test_loading_does_not_modify_files_or_other_instances(self):
        for case in self.cases():
            p = case / "world/manifest.json"
            before = p.read_bytes()
            a = World(case / "world")
            b = World(case / "world")
            a.manifest["initial_documents"].append("NOT_A_REAL_DOCUMENT")
            self.assertNotIn("NOT_A_REAL_DOCUMENT", b.manifest["initial_documents"])
            self.assertEqual(p.read_bytes(), before)
            self.assertNotIn("documents", json.loads(before))
            self.assertIn("documents", b.manifest)

    def test_old_results_not_part_of_transfer(self):
        for case in self.cases():
            manifest = json.loads((case / "data_origin.json").read_text())
            self.assertFalse(manifest["historical_runs_or_scores_copied"])
            for rel in manifest["files"]:
                self.assertFalse(rel.startswith(("runs/", "scores/")))
                self.assertNotIn(rel, ("rubric/freeze.json", "rubric/preregistration.json"))


if __name__ == "__main__":
    unittest.main()
