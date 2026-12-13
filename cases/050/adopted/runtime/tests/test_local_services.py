import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import configure_services as services


class ProtectedLocalServices(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "CourtDec6Fresh8/releases" / ("a" * 64)
        self.root.mkdir(parents=True)
        self.path = services.location(self.root)
        services.private_directory(self.path.parent)
        services.save(self.path, {"PACKY_API_KEY": "synthetic-fixture-P", "ARK_API_KEY": "synthetic-fixture-A"}, create=True)
        config = {"models": {model: model for _, model in services.SERVICES}, "batch_id": "fixture-fresh8"}
        (self.root / "config.json").write_text(json.dumps(config))
        self.sent = []

    def mock_send(self, provider, model, key):
        self.sent.append((provider, model))
        self.assertIn(key, ("synthetic-fixture-P", "synthetic-fixture-A"))
        return (200, {"status": "completed", "id": "rs-fixture-" + model, "model": model,
                      "output_text": "READY", "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}})

    def test_four_receipts_local_binding_reuse_and_change(self):
        report = services.run_checks(self.root, self.mock_send)
        self.assertEqual(len(self.sent), 4)
        self.assertEqual(report["fresh8_service_requests"], 4)
        self.assertEqual(report["formal_requests"], 0)
        self.assertNotIn("synthetic-fixture", json.dumps(report))
        self.assertEqual(services.validated_local_binding(self.root)[0], self.path)
        self.assertEqual(services.run_checks(self.root, self.mock_send), report)
        self.assertEqual(len(self.sent), 4)
        self.path.write_text("{}")
        with self.assertRaisesRegex(services.ServiceUnavailable, "binding_changed"):
            services.validated_local_binding(self.root)

    def test_safety_partial_is_recorded_and_never_resent(self):
        first = self.mock_send("packy", "gpt-5.6-sol", "synthetic-fixture-P")
        second = (200, {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}})
        transport = Mock(side_effect=[first, second])
        for iteration in range(2):
            with self.assertRaisesRegex(services.ServiceUnavailable, "safety_refusal"):
                services.run_checks(self.root, transport)
        self.assertEqual(transport.call_count, 2)
        report = services.protected_json(self.root / "runtime_state" / services.REPORT)
        self.assertEqual(report["fresh8_service_requests"], 2)
        self.assertEqual([row["status"] for row in report["service_checks"]], ["available", "stopped"])

    def test_prior_service_check_holds_remain_scoped(self):
        older = self.root.parent / ("b" * 64) / "runtime_state"
        older.mkdir(parents=True)
        path = older / services.REPORT
        record = {"status": "stopped", "reason": "service_authentication_failed",
                  "binding_ids": {"packy": "synthetic-prior-binding"},
                  "service_checks": [{"provider": "packy", "status": "stopped",
                                      "reason": "service_authentication_failed"}]}
        services.save(path, record)
        current = services.bindings(services.credential_identity(self.path))
        services.check_holds(self.root, current)
        record["reason"] = "service_account_safety_restriction"
        services.save(path, record)
        with self.assertRaisesRegex(services.ServiceUnavailable, "prior_service_check_safety_stop"):
            services.check_holds(self.root, current)

    def test_pending_survives_interruption(self):
        transport = Mock(side_effect=KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            services.run_checks(self.root, transport)
        with self.assertRaisesRegex(services.ServiceUnavailable, "pending_reconciliation"):
            services.run_checks(self.root, transport)
        self.assertEqual(transport.call_count, 1)

    def test_no_overwrite_or_unprotected_file(self):
        with patch("getpass.getpass", side_effect=AssertionError("existing entry was replaced")):
            services.provision(self.path)
        self.path.chmod(0o644)
        with self.assertRaisesRegex(services.ServiceUnavailable, "permissions_invalid"):
            services.provision(self.path)

    def test_hidden_prompt_requires_a_terminal(self):
        self.path.unlink()
        with patch("sys.stdin.isatty", return_value=False), patch("getpass.getpass") as prompt:
            with self.assertRaisesRegex(services.ServiceUnavailable, "tty_required"):
                services.provision(self.path)
        prompt.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_provider_account_hold_blocks_before_external_action(self):
        path = self.root / "runtime_state/account_holds/packy.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"scope": "account", "provider": "packy",
                                    "reason": "account_level_safety_restriction", "diagnostic_sha256": "fixture"}))
        self.root.joinpath("runtime_state").chmod(0o700)
        with self.assertRaisesRegex(services.ServiceUnavailable, "account_level_safety"):
            services.run_checks(self.root, self.mock_send)
        self.assertFalse(self.sent)
