"""Synthetic exclusion statistics and delivery checks; external network forbidden."""
import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import aggregate
import deliver
import freeze


class ExclusionReportingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="court-exclusion-reporting-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        for owner in (aggregate, deliver, freeze):
            patcher = mock.patch.object(owner, "ROOT", self.root)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(freeze, "MANIFEST", self.root / "freeze/manifest.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.network = mock.Mock(side_effect=AssertionError("network_forbidden"))
        for target in ("socket.socket.connect", "socket.socket.connect_ex", "socket.create_connection", "urllib.request.urlopen"):
            patcher = mock.patch(target, self.network)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.version = freeze.create()["version"]
        self.state = {"mock": False, "cases": {case_id: {"status": "provider_blocked", "reason": "offline_checks_passed"}
                     for case_id in aggregate.CASE_IDS}}

    def tearDown(self):
        self.network.assert_not_called()

    def save(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def attempts(self, case_id, records, version=None):
        self.save("cases/" + case_id + "/runs/gpt_r1/run_config.json",
                  {"mock": False, "content_fingerprint": version or self.version})
        path = self.root / "cases" / case_id / "runs/gpt_r1/call_attempts.jsonl"
        path.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")

    def test_inherited_hold_is_not_a_current_provider_refusal(self):
        for case_id in aggregate.CASE_IDS:
            self.save("runtime_state/exclusions/" + case_id + ".json", {
                "status": "provider_blocked", "reason": "historical_credential_scope_unverified",
                "scope": "credential_unverified", "score": None, "exclude_from_aggregate": True})
        result = aggregate.build(self.state)
        self.assertIsNone(result["provider_rejection_rate"])
        self.assertEqual(result["provider_blocked_coverage_rate"], 1)
        self.assertEqual(result["actual_safety_rejection_count"], 0)
        self.assertEqual(result["provider_response_case_count"], 0)
        self.assertEqual(result["formal_evaluation_completed_count"], 0)
        self.assertEqual(result["cases"]["029"]["reason"], "historical_credential_scope_unverified")
        self.assertIsNone(result["cases"]["029"]["score"])

    def test_rejection_requires_current_response_and_is_deduplicated(self):
        base = {"request_hash": "a" * 64, "attempt": 1, "provider": "packy", "ok": False,
                "error_code": "provider_blocked", "dispatch_attempted": True, "provider_response_received": True}
        self.attempts("029", [base, base])
        self.attempts("031", [{**base, "ok": True, "error_code": None}])
        self.attempts("059", [{**base, "provider_response_received": False}])
        self.attempts("061", [base], version="old-freeze")
        result = aggregate.build(self.state)
        self.assertEqual(result["provider_rejection_rate"], 0.5)
        self.assertEqual(result["actual_safety_rejection_count"], 1)
        self.assertEqual(result["provider_response_cases"], ["029", "031"])
        self.assertEqual(result["provider_rejection_cases"], ["029"])
        self.assertEqual(result["formal_score_combinations_completed"], 0)

    def test_exclusion_zip_contains_redacted_provenance_not_formal_completion(self):
        self.save("runtime_state/exclusions/029.json", {"status": "provider_blocked", "reason": "credential_scope_unverified",
                  "provider": "packy", "scope": "credential", "account_restriction_confirmed": False})
        source = self.save("runtime_state/historical-safety-evidence.json", {
            "reconciliation": {"provider_error_markers": {"credential_disabled": True, "account_disabled": False}},
            "unapproved_raw_field": "must-not-be-copied"})
        self.save("runtime_state/account_holds/packy.json", {"scope": "credential", "reason": "safety_hold",
                  "account_restriction_confirmed": False, "provenance": {"origin": "historical_import",
                  "restriction_scope": "credential", "account_restriction_confirmed": False,
                  "diagnostic_sha256": "b" * 64, "raw_response": "must-not-be-copied"}})
        result = deliver.package_case("029", mock=False)
        self.assertEqual(result["delivery_kind"], "exclusion_audit")
        self.assertFalse(result["formal_evaluation_completed"])
        self.assertEqual(result["formal_score_combinations_completed"], 0)
        self.assertIsNone(result["score"])
        self.assertTrue(result["exclude_from_aggregate"])
        self.assertNotIn("-formal-", Path(result["archive"]).name)
        self.assertIn("exclusion_results", Path(result["archive"]).parts)
        verified = deliver.verify_archive(result["archive"])
        self.assertEqual(verified["delivery_kind"], "exclusion_audit")
        with zipfile.ZipFile(result["archive"]) as bundle:
            evidence = json.loads(bundle.read("audit/exclusion_evidence.json"))
            self.assertFalse(evidence["account_restriction_confirmed"])
            self.assertNotIn("must-not-be-copied", json.dumps(evidence))
            self.assertEqual(evidence["source_evidence"][0]["source_sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(evidence["source_evidence"][1]["redacted_summary"]["provenance"]["diagnostic_sha256"], "b" * 64)

    def test_current_conclusion_is_used_before_batch_snapshot_is_written(self):
        result = deliver.package_case("029", mock=False, conclusion={"status": "provider_blocked",
                                      "reason": "provider_account_hold", "provider_scope": "unverified"})
        self.assertEqual(result["delivery_kind"], "exclusion_audit")
        self.assertEqual(result["reason"], "provider_account_hold")
        self.assertFalse(result["formal_evaluation_completed"])

    def test_zip_hash_validation_detects_modified_record(self):
        self.save("runtime_state/exclusions/029.json", {"status": "skipped_risk", "reason": "synthetic_risk"})
        result = deliver.package_case("029", mock=False)
        broken = Path(result["archive"]).with_name("synthetic-corrupt.zip")
        with zipfile.ZipFile(result["archive"]) as original, zipfile.ZipFile(broken, "w") as rewritten:
            for name in original.namelist():
                rewritten.writestr(name, b"{}" if name == "audit/exclusion_evidence.json" else original.read(name))
        with self.assertRaisesRegex(RuntimeError, "delivery_zip_hash_mismatch"):
            deliver.verify_archive(broken)


if __name__ == "__main__":
    unittest.main()
