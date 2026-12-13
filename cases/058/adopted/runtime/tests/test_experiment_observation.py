import json
from pathlib import Path
import tempfile
import unittest

import formal_status
from engine.experiment import experiment_id, request_context
from scoring.formal import digest, file_digest


class ExperimentObservationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.run = self.root / "cases/050/runs/gpt_r1"
        self.identity = {"mock": False, "case": "050", "run": "gpt_r1",
                         "content_fingerprint": "f" * 64, "experiment_id": experiment_id()}
        self.write(self.run / "run_config.json", self.identity)
        self.write(self.root / "freeze/manifest.json", {"version": "f" * 64})
        self.write(self.root / "config.json", {"batch_id": experiment_id()})
        self.prefix = request_context(self.run, "")

    def write(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value) + "\n", encoding="utf-8")

    def make_receipt(self, context="step-0"):
        slot = self.prefix + context + "/1"
        logical = digest({"slot": slot, "kind": "logical"})
        physical = digest({"slot": slot, "kind": "physical"})
        record = {"slot": slot, "provider": "packy", "model": "fixture-model", "reported_model": "fixture-model",
                  "request_hash": logical, "physical_request_hash": physical, "attempt": 1, "ok": True,
                  "input_tokens": 1, "output_tokens": 2, "total_tokens": 3, "usage_unknown": False}
        reply = {"items": []}
        response = {"text": json.dumps(reply), "raw_id": "fixture-receipt",
                    "model_identity": {"match": "exact", "requested_model": "fixture-model",
                                       "reported_model": "fixture-model"},
                    "usage": {"input_tokens": 1, "output_tokens": 2, "total_tokens": 3}}
        path = self.run / "call_cache" / (logical + ".json")
        self.write(path, {"request_hash": logical, "record": record, "response": response})
        self.write(self.run / "quality_usage_ledger.jsonl", record)
        return record, path, reply

    def test_requests_follow_identity_and_restart(self):
        self.assertEqual(request_context(self.run, "step-3"), self.prefix + "step-3")
        self.assertNotEqual(request_context(self.run, "step-3"), request_context(self.run, "step-4"))
        for name, value in (("experiment_id", "previous-experiment"), ("case", "051"), ("run", "seed_r1")):
            with self.subTest(name=name):
                self.write(self.run / "run_config.json", {**self.identity, name: value})
                with self.assertRaisesRegex(ValueError, "foreign_experiment_session"):
                    request_context(self.run, "step-3")
        self.write(self.run / "run_config.json", {**self.identity, "mock": True})
        self.assertEqual(request_context(self.run, "step-3"), "step-3")

    def test_attempts_deduplicate_and_keep_pending_separate(self):
        record, _, _ = self.make_receipt()
        self.write(self.run / "call_attempts.jsonl", record)
        self.write(self.run / "inflight_request.json", {**record, "attempt": 2})
        self.write(self.run / "unknown_dispatch.json", {**record, "slot": "previous-experiment/step-1"})
        self.write(self.root / "runtime_state/service_binding.json", {"service_checks": [{"http_status": 200}]})
        self.write(self.root / "runtime_state/local_service_binding.json", {
            "fresh8_service_requests": 3, "service_checks": [
                {"status": "available", "http_status": 200, "receipt_id_sha256": "a" * 64},
                {"status": "stopped"}, {"status": "dispatch_pending"}]})
        self.write(self.root / "screening/manifest.json", {"cases": {"043": {"status": "skipped_risk"}}})
        self.write(self.root / "cases/050/offline_tests/gpt_r1/call_attempts.jsonl", record)
        result = formal_status.report(self.root)
        row = result["cases"]["050"]
        self.assertEqual((row["request_attempts"], row["finished_attempts"], row["successful_receipts"],
                          row["inflight"], row["delivery_unknown"], row["scores"]), (2, 1, 1, 1, 0, 0))
        self.assertEqual(result["service_checks"]["referenced_http_200_receipts"], 1)
        self.assertEqual(result["service_checks"]["fresh8_service_requests"], 3)
        self.assertEqual(result["service_checks"]["fresh8_successful_receipts"], 1)
        self.assertEqual(result["service_checks"]["fresh8_dispatch_pending"], 1)
        self.assertEqual(result["service_checks"]["fresh8_stopped"], 1)
        self.assertEqual(result["cases"]["043"]["runs"]["gpt_r1"]["phase"], "skipped_risk")
        self.assertEqual(result["cases"]["058"]["runs"]["seed_r1"]["completed_steps"], 0)
        self.assertFalse(row["runs"]["gpt_r1"]["active_worker"])

    def test_partial_grader_requires_its_bound_receipt(self):
        record, path, reply = self.make_receipt("formal-score-gpt-initial")
        proof = {key: record[key] for key in ("request_hash", "physical_request_hash", "slot", "provider", "model", "attempt")}
        proof.update(cache_sha256=file_digest(path), response_sha256=digest(reply),
                     usage_ledger="quality_usage_ledger.jsonl")
        folder = self.run / "formal_scores"
        binding = {"run_config_sha256": digest(self.identity)}
        self.write(folder / "binding.json", binding)
        self.write(folder / "summary.json", {"mock": False, "run": "gpt_r1", "binding_sha256": digest(binding),
                    "graders": {name: {"status": "completed", "percent": 0} for name in ("gpt", "seed")}})
        self.write(folder / "grader_gpt.json", {"provider": "packy", "status": "completed", "mock": False,
                                               "receipts": [proof], "binding_sha256": digest(binding)})
        self.assertEqual(formal_status.report(self.root)["cases"]["050"]["scores"], 1)
        path.unlink()
        self.assertEqual(formal_status.report(self.root)["cases"]["050"]["scores"], 0)


if __name__ == "__main__":
    unittest.main()
