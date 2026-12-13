"""Focused synthetic regressions for formal scoring, receipts and delivery.

All model transport is an in-process fixture and socket access is forbidden.
The tests exercise the non-mock scoring path in temporary isolated directories;
their synthetic receipts and scores are never retained as formal results.
"""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import aggregate
import deliver
import freeze
import risk_gate
from engine import llm
from engine.ledger import Ledger
from engine.journal import Journal
from scoring import formal


class FormalLaunchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="court-synthetic-formal-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.network = mock.Mock(side_effect=AssertionError("external_network_forbidden"))
        for target in ("socket.socket.connect", "socket.socket.connect_ex",
                       "socket.create_connection", "urllib.request.urlopen"):
            patcher = mock.patch(target, self.network)
            patcher.start()
            self.addCleanup(patcher.stop)
        for patcher in (mock.patch.object(risk_gate, "STATE", self.root / "runtime_state"),
                        mock.patch.object(llm, "assert_runtime_allowed", return_value=None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self):
        self.network.assert_not_called()

    def test_unlimited_and_independent_ledger_caps(self):
        path = self.root / "usage.jsonl"
        run = self.root / "run"
        unlimited = Ledger(path, None, run_dir=run, case_cap=None)
        self.assertFalse(unlimited.exhausted())
        unlimited.add(total_tokens=12, ok=True)
        self.assertFalse(unlimited.exhausted())
        self.assertTrue(Ledger(path, 12, run_dir=run, case_cap=None).exhausted())
        self.assertTrue(Ledger(path, None, run_dir=run, case_cap=12).exhausted())
        self.assertFalse(Ledger(path, 13, run_dir=run, case_cap=13).exhausted())
        unlimited.add(total_tokens=200_000_001, ok=True)
        self.assertGreater(unlimited.used, 200_000_000)
        self.assertFalse(unlimited.exhausted())
        self.assertFalse(Ledger(path, run_dir=run).exhausted())

    def fixture_snapshot(self, case, run, mock=False):
        subjective = [{"id": "Q01", "method": "model", "max_points": 2}]
        objective = [{"id": "O01", "status": "scored", "score": 1, "max_points": 2,
                      "evidence": ["synthetic_event"], "reason": "Synthetic objective fixture."}]
        binding = {"fixture": "synthetic-no-network", "run": run.name}
        return {
            "binding": binding,
            "binding_sha256": formal.digest(binding),
            "world": types.SimpleNamespace(manifest={"case_id": case.name}, registration={}),
            "completion": {"complete": True, "protocol": "synthetic-only"},
            "mock": False,
            "objective": objective,
            "subjective": subjective,
            "na": [],
            "events": [{"event_id": "synthetic_event", "meta": {}}],
            "rubric": {"criteria": objective + subjective,
                       "penalty_policy": {"severity_points": {}, "primary_model_penalties": False}},
            "payload": {"allowed_evidence_ids": ["synthetic_event"], "artifacts": [],
                        "record": [{"event_id": "synthetic_event", "text": "Synthetic evidence."}]},
        }

    def fixture_scorer(self, provider, ledger):
        backend = llm.ResponsesBackend.__new__(llm.ResponsesBackend)
        backend.provider = provider
        backend.model = "synthetic-" + provider
        backend.effort = "high"
        backend.ledger = ledger
        backend.recovery = dict(llm.RECOVERY_DEFAULTS)
        backend.max_output_tokens = 16384 if provider == "packy" else 32768
        backend.store = False if provider == "ark" else None
        backend.role = "SCORER"
        backend.timeout = 600
        backend.base = "https://offline.invalid/v1"
        backend.key = "synthetic-transport-fixture-only"
        backend.transport = "http"

        def request(body):
            self.transport_calls.append((ledger.run_id, provider, body["max_output_tokens"]))
            score = 2 if provider == "packy" else 1
            reply = {"items": [{"id": "Q01", "score": score, "evidence": ["synthetic_event"],
                                 "reason": "Synthetic rubric assessment."}], "severe_errors": []}
            return {"id": "synthetic-response-" + str(len(self.transport_calls)),
                    "status": "completed", "model": backend.model,
                    "output_text": json.dumps(reply),
                    "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}

        backend._request = request
        return backend

    def test_grader_restart_reuses_successful_receipt(self):
        self.transport_calls = []
        case = self.root / "cases" / "029"
        run = case / "runs" / "gpt_r1"
        save_immutable = formal.immutable
        interrupted = []

        def crash_before_result(path, value):
            if path.name == "result.json" and not interrupted:
                interrupted.append(True)
                raise RuntimeError("synthetic_crash_after_successful_receipt")
            return save_immutable(path, value)

        with mock.patch.object(formal, "_snapshot", self.fixture_snapshot), \
                mock.patch.object(llm, "scorer", self.fixture_scorer), \
                mock.patch.object(llm, "assert_dispatch_allowed", return_value=None), \
                contextlib.redirect_stdout(io.StringIO()):
            with mock.patch.object(formal, "immutable", crash_before_result):
                with self.assertRaisesRegex(RuntimeError, "synthetic_crash_after_successful_receipt"):
                    formal.grade_formal(case, run, mock=False)
            self.assertEqual(len(self.transport_calls), 1)
            result = formal.grade_formal(case, run, mock=False)
            self.assertEqual(result["status"], "completed")
            self.assertEqual(len(self.transport_calls), 2)
            self.assertEqual(len(list(formal.rows(run / "quality_usage_ledger.jsonl"))), 2)

    def test_grader_unknown_dispatch_survives_repeated_restart(self):
        self.transport_calls = []
        case = self.root / "cases" / "029"
        run = case / "runs" / "gpt_r1"
        formal.save(run / "inflight_request.json", {
            "request_hash": "a" * 64, "provider": "packy", "model": "synthetic-packy",
            "role": "SCORER", "attempt": 1, "slot": "formal-score-gpt-initial/1", "started_at": 1,
        })
        with mock.patch.object(formal, "_snapshot", self.fixture_snapshot), \
                mock.patch.object(llm, "scorer", self.fixture_scorer), \
                mock.patch.object(llm, "assert_dispatch_allowed", return_value=None), \
                contextlib.redirect_stdout(io.StringIO()):
            for _ in range(3):
                with self.assertRaisesRegex(RuntimeError, "unknown_dispatch_requires_reconciliation"):
                    formal.grade_formal(case, run, mock=False)
        self.assertEqual(self.transport_calls, [])
        self.assertTrue((run / "unknown_dispatch.json").is_file())
        self.assertFalse((run / "inflight_request.json").exists())
        self.assertEqual(len(list(formal.rows(run / "call_attempts.jsonl"))), 1)

    def test_production_grader_factory_models_and_receipts(self):
        case = self.root / "cases" / "029"
        run = case / "runs" / "gpt_r1"
        requests = []

        def transport(backend, body):
            requests.append((backend.provider, body["model"], body["reasoning"]["effort"]))
            reply = {"items": [{"id": "Q01", "score": 1, "evidence": ["synthetic_event"],
                                 "reason": "Synthetic transport fixture."}], "severe_errors": []}
            return {"id": "synthetic-production-factory", "status": "completed", "model": body["model"],
                    "output_text": json.dumps(reply),
                    "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}

        fixture_environment = {"PACKY_API_KEY": "synthetic-offline-packy", "ARK_API_KEY": "synthetic-offline-ark"}
        with mock.patch.object(formal, "_snapshot", self.fixture_snapshot), \
                mock.patch.object(llm.os, "environ", fixture_environment), \
                mock.patch.object(llm.ResponsesBackend, "_request", transport), \
                mock.patch.object(llm, "assert_dispatch_allowed", return_value=None), \
                contextlib.redirect_stdout(io.StringIO()):
            result = formal.grade_formal(case, run, mock=False)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(requests, [("packy", "gpt-6-sol", "high"), ("ark", "doubao-seed-evolving", "high")])
        self.assertEqual(len(list(formal.rows(run / "quality_usage_ledger.jsonl"))), 2)

    def test_invalid_grader_reference_repairs_only_unvalidated_items(self):
        from scoring.packing import expand_payload
        case = self.root / "cases" / "029"
        requests = []
        counts = {}

        def snapshot(case, run, mock=False):
            value = self.fixture_snapshot(case, run, mock)
            value["subjective"].append({"id": "Q02", "method": "model", "max_points": 2})
            value["rubric"]["criteria"].append(value["subjective"][-1])
            return value

        def scorer(provider, ledger):
            backend = self.fixture_scorer(provider, ledger)

            def request(body):
                identity = (ledger.run_id, provider)
                counts[identity] = counts.get(identity, 0) + 1
                input_text = body["input"][0]["content"][0]["text"] if provider == "packy" else body["input"]
                payload = expand_payload(json.loads(input_text))
                requested = [item["id"] for item in payload["criteria"]]
                requests.append((identity, requested))
                if counts[identity] == 1:
                    self.assertEqual(requested, ["Q01", "Q02"])
                    items = [{"id": "Q01", "score": 2, "evidence": ["synthetic_event"], "reason": "Valid original assessment."},
                             {"id": "Q02", "score": 2, "evidence": ["nonexistent_event"], "reason": "Invalid synthetic citation."}]
                else:
                    self.assertEqual(counts[identity], 2)
                    self.assertEqual(requested, ["Q02"])
                    fixed = payload["repair_context"]["immutable_validated_items"]
                    self.assertEqual([(item["id"], item["score"]) for item in fixed], [("Q01", 2)])
                    items = [{"id": "Q02", "score": 1, "evidence": ["synthetic_event"], "reason": "Corrected only invalid item."}]
                return {"id": "synthetic-repair-" + str(len(requests)), "status": "completed", "model": backend.model,
                        "output_text": json.dumps({"items": items, "severe_errors": []}),
                        "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}

            backend._request = request
            return backend

        with mock.patch.object(formal, "_snapshot", snapshot), \
                mock.patch.object(llm, "scorer", scorer), \
                mock.patch.object(llm, "assert_dispatch_allowed", return_value=None), \
                contextlib.redirect_stdout(io.StringIO()):
            for run_name in formal.RUNS:
                run = case / "runs" / run_name
                result = formal.grade_formal(case, run, mock=False)
                self.assertEqual(result["status"], "completed")
                for grader in formal.GRADERS:
                    grade = formal.load(run / "formal_scores" / ("grader_" + grader + ".json"))
                    self.assertEqual(grade["repair_rounds"], 1)
                    self.assertEqual([(item["id"], item["score"], item["assessment_round"]) for item in grade["items"]],
                                     [("Q01", 2, "00000000"), ("Q02", 1, "00000001")])
                self.assertEqual(formal.grade_formal(case, run, mock=False), result)
            matrix = formal.build_four_scores(case)
        self.assertEqual(len(matrix["scores"]), 4)
        self.assertEqual(len(requests), 8)
        self.assertEqual(sorted(path.name for path in (case / "runs").iterdir()), ["gpt_r1", "seed_r1"])

    def test_dual_formal_grades_receipts_matrix_aggregate_and_zip(self):
        self.transport_calls = []
        case = self.root / "cases" / "029"
        case.mkdir(parents=True)
        marker = self.root / "synthetic_source.py"
        marker.write_text("synthetic_only = True\n", encoding="utf-8")
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(freeze, "ROOT", self.root))
            stack.enter_context(mock.patch.object(freeze, "MANIFEST", self.root / "freeze/manifest.json"))
            stack.enter_context(mock.patch.object(deliver, "ROOT", self.root))
            stack.enter_context(mock.patch.object(aggregate, "ROOT", self.root))
            stack.enter_context(mock.patch.object(formal, "_snapshot", self.fixture_snapshot))
            stack.enter_context(mock.patch.object(llm, "scorer", self.fixture_scorer))
            stack.enter_context(mock.patch.object(llm, "assert_dispatch_allowed", return_value=None))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            version = freeze.create()["version"]
            for run_name in formal.RUNS:
                run = case / "runs" / run_name
                formal.save(run / "run_config.json", {"mock": False, "content_fingerprint": version})
                formal.save(run / "summary.json", {"mock": False, "status": "completed"})
                formal.save(run / "state.json", {"stage": "done"})
                Journal(run / "author_events.jsonl").append({"event_id": "synthetic_event", "meta": {}})
                result = formal.grade_formal(case, run, mock=False)
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["graders"]["gpt"]["percent"], 75)
                self.assertEqual(result["graders"]["seed"]["percent"], 50)
                for grader in formal.GRADERS:
                    record = formal.load(run / "formal_scores" / ("grader_" + grader + ".json"))
                    self.assertEqual(len(record["receipts"]), 1)
                    self.assertEqual(formal._verify_proof(run, record["receipts"][0])["items"][0]["id"], "Q01")
                self.assertEqual(formal.grade_formal(case, run, mock=False), result)
            self.assertEqual(len(self.transport_calls), 4)
            matrix = formal.build_four_scores(case)
            self.assertEqual(len(matrix["scores"]), 4)
            self.assertEqual(freeze.verify()["version"], version)
            state = {"mock": False, "cases": {
                identifier: {"status": "completed" if identifier == "029" else "skipped_risk",
                             "reason": "synthetic-only"}
                for identifier in aggregate.CASE_IDS}}
            stats = aggregate.build(state)
            self.assertEqual(stats["common_valid_cases"], ["029"])
            self.assertEqual(stats["comparison"]["gpt"]["mean_percent"], 62.5)
            self.assertIsNone(stats["cases"]["024"]["score"])
            self.assertTrue(stats["cases"]["024"]["exclude_from_aggregate"])
            for blocked_status in ("skipped_risk", "provider_blocked"):
                state["cases"]["029"]["status"] = blocked_status
                excluded = aggregate.build(state)
                self.assertEqual(excluded["common_valid_cases"], [])
                self.assertIsNone(excluded["cases"]["029"]["score"])
                self.assertTrue(excluded["cases"]["029"]["exclude_from_aggregate"])
                self.assertIsNone(excluded["comparison"]["gpt"]["mean_percent"])
            state["cases"]["029"]["status"] = "completed"
            lawyer_cache = case / "runs/gpt_r1/call_cache/attorney-private-cache.json"
            lawyer_cache.write_text('{"synthetic_attorney_cache": true}', encoding="utf-8")
            delivery = deliver.package_case("029", mock=False)
            self.assertTrue(delivery["zip_verified"])
            self.assertEqual(delivery["delivery_kind"], "formal_scores")
            self.assertTrue(delivery["formal_evaluation_completed"])
            self.assertEqual(delivery["formal_score_combinations_completed"], 4)
            with zipfile.ZipFile(delivery["archive"]) as bundle:
                self.assertIsNone(bundle.testzip())
                self.assertIn("case/formal_scores/four-scores.json", bundle.namelist())
                self.assertIn("case/formal_scores/four-scores.csv", bundle.namelist())
                self.assertFalse(any("attorney-private-cache" in name for name in bundle.namelist()))
                self.assertEqual(sum("/call_cache/" in name for name in bundle.namelist()), 4)
                for run_name in formal.RUNS:
                    name = "case/runs/" + run_name + "/formal_scores/summary.json"
                    self.assertEqual(json.loads(bundle.read(name))["status"], "completed")
                extracted = self.root / "formal_results" / "synthetic-extracted"
                bundle.extractall(extracted)
                for run_name in formal.RUNS:
                    run = extracted / "case/runs" / run_name
                    for grader in formal.GRADERS:
                        record = formal.load(run / "formal_scores" / ("grader_" + grader + ".json"))
                        self.assertEqual(formal._verify_proof(run, record["receipts"][0])["items"][0]["id"], "Q01")
            state_file = case / "runs/gpt_r1/state.json"
            state_file.unlink()
            with self.assertRaisesRegex(RuntimeError, "formal_delivery_state_missing"):
                deliver.package_case("029", mock=False)
            self.assertEqual(aggregate.build(state)["formal_evaluation_completed_count"], 0)
            self.assertEqual(freeze.verify()["version"], version)
            marker.write_text("synthetic_only = False\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "frozen_source_hash_changed"):
                freeze.verify()


if __name__ == "__main__":
    unittest.main()
