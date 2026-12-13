"""Delivery contracts checked with temporary synthetic cases."""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import deliver


class DeliveryOutcomeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.case = self.root / "cases" / "050"
        self.case.mkdir(parents=True)
        for patcher in (mock.patch.object(deliver, "ROOT", self.root),
                        mock.patch.object(deliver, "verify", return_value={"version": "synthetic-freeze"})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def publish(self, status, reason):
        record = deliver.package_case("050", False, outcome={"status": status, "reason": reason})
        sidecar = Path(record["archive"]).parent / "delivery.json"
        self.assertEqual(deliver.verify_delivery(sidecar), record)
        return record

    def test_blockers_and_failures_have_sanitized_outcome_and_null_score(self):
        partial = self.case / "runs/gpt_r1/partial.json"
        partial.parent.mkdir(parents=True)
        partial.write_text("private synthetic content")
        for status, reason, kind in (
            ("provider_blocked", "provider_account_hold", "blocker"),
            ("skipped_risk", "dynamic_credential_material", "blocker"),
            ("grading_failure", "formal_grading_incomplete", "failure"),
            ("environment_failure", "case_state_unreadable", "failure"),
            ("reconciliation_required", "unknown_dispatch_requires_reconciliation", "blocker"),
        ):
            with self.subTest(status=status):
                record = self.publish(status, reason)
                self.assertEqual(record["artifact_kind"], kind)
                self.assertEqual(record["outcome"], {"status": status, "reason": reason, "score": None})
                with zipfile.ZipFile(record["archive"]) as bundle:
                    self.assertFalse(any(name.startswith("case/") for name in bundle.namelist()))
                    self.assertEqual(json.loads(bundle.read("DELIVERY_MANIFEST.json"))["outcome"], record["outcome"])
        self.assertEqual(self.publish("environment_failure", partial.read_text())["outcome"]["reason"], "environment_failure")

    def test_uncommitted_publication_preserves_previous_verified_archive(self):
        original = self.publish("blocked_history", "historical_ownership_not_verified")
        with mock.patch.object(deliver, "atomic", side_effect=OSError("synthetic write interruption")):
            with self.assertRaises(OSError):
                deliver.package_case("050", False, outcome={"status": "blocked_dependency", "reason": "formal_credentials_unavailable"})
        sidecar = Path(original["archive"]).parent / "delivery.json"
        self.assertEqual(deliver.verify_delivery(sidecar), original)

    def test_standalone_lookup_preserves_risk_and_account_hold(self):
        directory = self.root / "risk_state/account_exclusions"
        directory.mkdir(parents=True)
        (directory / "packy.json").write_text(json.dumps({"status": "provider_blocked"}))
        blocked = deliver.package_case("050", False)
        self.assertEqual(blocked["outcome"], {"status": "blocked_dependency", "reason": "unclassified_prior_provider_hold", "score": None})
        excluded = self.root / "runtime_state/exclusions/050.json"
        excluded.parent.mkdir(parents=True)
        excluded.write_text(json.dumps({"case_id": "050", "status": "skipped_risk", "reason": "dynamic_credential_material"}))
        self.assertEqual(deliver.package_case("050", False)["outcome"]["status"], "skipped_risk")

    def test_tampering_with_manifest_or_members_is_rejected(self):
        artifact = self.root / "screening/manifest.json"
        artifact.parent.mkdir()
        artifact.write_text("{}")
        record = self.publish("provider_blocked", "provider_account_hold")
        archive = Path(record["archive"])
        expected = {key: value for key, value in record.items() if key not in {"archive", "archive_sha256", "zip_verified"}}
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("audit/screening/manifest.json", "changed")
            bundle.writestr("DELIVERY_MANIFEST.json", json.dumps(expected))
        with self.assertRaisesRegex(ValueError, "member_checksum_mismatch"):
            deliver.verify_archive(archive, expected)
        with self.assertRaisesRegex(ValueError, "archive_checksum_mismatch"):
            deliver.verify_delivery(archive.parent / "delivery.json")
        record = self.publish("grading_failure", "formal_grading_incomplete")
        sidecar = Path(record["archive"]).parent / "delivery.json"
        record["outcome"]["score"] = 0
        sidecar.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "manifest_mismatch"):
            deliver.verify_delivery(sidecar)


if __name__ == "__main__":
    unittest.main()
