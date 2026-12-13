from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import risk_gate
import run_batch
from engine import llm
from engine.ledger import Ledger
from engine.registry import registration, verify_adapter
from engine.world import World


CASE_IDS = ("043", "050", "051", "052", "054", "056", "057", "058")


class Dec6IntegrationTests(unittest.TestCase):
    def test_fresh_release_preserves_reclassified_original_without_account_hold(self):
        with tempfile.TemporaryDirectory() as temporary, \
                mock.patch.object(risk_gate, "STATE", Path(temporary)):
            raw = risk_gate.FROZEN_ACCOUNT_HOLDS / "packy.json"
            self.assertTrue(raw.is_file())
            self.assertIsNone(risk_gate.account_hold("packy"))

    def test_single_lawyer_mode_schedules_one_session_with_dual_graders(self):
        screening = {"cases": {case_id: {"status": "approved", "reason": "synthetic"}
                                for case_id in CASE_IDS}}
        with mock.patch.object(run_batch, "verify", return_value={"version": "synthetic"}), \
                mock.patch.object(run_batch, "read_json", side_effect=[screening, json.loads(Path("config.json").read_text())]):
            state = run_batch.initial_state(False, ("050",), ("gpt_r1",))
        self.assertEqual(state["selected_runs"], ["gpt_r1"])
        self.assertEqual(set(state["cases"]["050"]["tasks"]), {"gpt_r1"})
        self.assertEqual(set(__import__("scoring.formal", fromlist=["GRADERS"]).GRADERS), {"gpt", "seed"})

    def test_all_case_adapters_load_with_declared_rounds(self):
        for case_id in CASE_IDS:
            registered = registration("CA-PILOT-" + case_id)
            verify_adapter(registered)
            world = World(Path("cases") / case_id / "world")
            self.assertEqual(world.declared_rounds, 14 if case_id == "043" else 5)
            self.assertFalse(world.execution_completion({}, [])["complete"])

    def test_packy_wire_input_is_list_and_logical_input_is_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run = root / "run"
            run.mkdir()
            ledger = Ledger(root / "usage.jsonl", None, run_dir=run, case_cap=None)
            with mock.patch.dict(os.environ, {"PACKY_API_KEY": "synthetic-not-a-secret", "COURT_CASE_ID": "050"}), \
                    mock.patch.object(llm, "assert_dispatch_allowed", return_value=None), \
                    mock.patch.object(llm, "assert_runtime_allowed", return_value="050"):
                backend = llm.ResponsesBackend("packy", "gpt-5.6-sol", "high", ledger)
                captured = []
                def transport(body):
                    captured.append(body)
                    return {"id": "synthetic", "status": "completed", "model": "gpt-5.6-sol",
                            "output_text": "ok", "usage": {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}
                backend._request = transport
                backend.call("Synthetic instruction.", "Synthetic input.", role="lawyer")
            self.assertIsInstance(captured[0]["input"], list)
            self.assertNotIn("max_output_tokens", captured[0])
            cache = json.loads(next((run / "call_cache").glob("*.json")).read_text())
            self.assertEqual(cache["original_request"]["input"], "Synthetic input.")
            self.assertEqual(cache["request"]["input"], captured[0]["input"])

    def test_lawyer_endpoint_cannot_receive_service_credentials(self):
        config = json.loads(Path("config.json").read_text())
        config["lawyer_profiles"]["gpt"].update(model="fixture-lawyer", base_url="https://lawyer.invalid/v1")
        env = {"PACKY_API_KEY": "fixture-service", "COURT_LAWYER_GPT_API_KEY": "fixture-lawyer"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(Path, "read_text", return_value=json.dumps(config)):
            lawyer = llm.candidate("packy", None, effort="high")
            self.assertEqual((lawyer.base, lawyer.key, lawyer.model), ("https://lawyer.invalid/v1", "fixture-lawyer", "fixture-lawyer"))
            self.assertEqual(llm.environment("packy", None).model, "gpt-6.1-sol")
            grader = llm.scorer("packy", None)
            self.assertEqual(grader.key, "fixture-service")
            self.assertNotEqual(grader.base, lawyer.base)
            del os.environ["COURT_LAWYER_GPT_API_KEY"]
            with self.assertRaisesRegex(llm.BackendError, "missing_credentials"):
                llm.candidate("packy", None)

    def test_disabled_token_is_a_dependency_of_its_verified_binding(self):
        with tempfile.TemporaryDirectory() as temporary, \
                mock.patch.object(risk_gate, "STATE", Path(temporary)):
            code = risk_gate.register_provider_failure(
                "050", "packy",
                {"message": "This token has been disabled for a content policy violation."},
                binding_id="formal:legacy",
            )
            self.assertEqual(code, "blocked_dependency")
            self.assertIsNone(risk_gate.account_hold("packy"))
            self.assertIsNone(risk_gate.exclusion("050"))
            for binding in ("formal:legacy", None):
                with self.assertRaisesRegex(risk_gate.DispatchBlocked, "provider_token_disabled"):
                    risk_gate.assert_runtime_allowed("051", "packy",binding_id=binding)
            self.assertEqual(risk_gate.assert_runtime_allowed("051","packy",binding_id="separately-authorized"),"051")

    def test_lookup_preserves_newer_and_unclassified_holds_across_releases(self):
        with tempfile.TemporaryDirectory() as temporary:
            releases=Path(temporary)/"releases"
            start=releases/risk_gate.MIRRORED_RELEASE
            new=releases/("b"*64)
            new.mkdir(parents=True)
            path=start/"runtime_state/account_holds/packy.json"
            path.parent.mkdir(parents=True)
            raw=(risk_gate.FROZEN_ACCOUNT_HOLDS/"packy.json").read_bytes()
            path.write_bytes(raw)
            self.assertIsNone(risk_gate.effective_hold("050","packy",root=new))
            path.write_bytes(raw+b"\n")
            self.assertEqual(risk_gate.effective_hold("050","packy",root=new)["reason"],"unclassified_prior_provider_hold")
            other=new/"runtime_state/exclusions/050.json"
            risk_gate.atomic(other,{"status":"provider_blocked","reason":"explicit_provider_safety_refusal"})
            self.assertEqual(risk_gate.effective_hold("050","packy",root=start)["reason"],"explicit_provider_safety_refusal")


if __name__ == "__main__":
    unittest.main()
