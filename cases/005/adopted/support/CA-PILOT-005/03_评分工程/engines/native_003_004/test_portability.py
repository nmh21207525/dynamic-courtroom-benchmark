"""Offline checks for portable lifecycle; no provider or CLI requests."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import control
import runner


class PortabilityTests(unittest.TestCase):
    def test_delivered_case_snapshot_and_patches(self):
        manifest = runner.verify()
        self.assertGreater(len(manifest["copied_files"]), 250)
        self.assertFalse(any("/runs/" in path or "/freezes/" in path for path in manifest["copied_files"]))
        engine = (runner.ROOT / "cases/004_Munoz/engine/engine.py").read_text()
        self.assertIn('"label": o["label"]', engine)
        self.assertNotIn('"required": o["required"]', engine)
        schema = (runner.ROOT / "cases/004_Munoz/engine/schemas.py").read_text()
        self.assertIn('"submit_brief", "write_artifact", "examine"', schema)

    def test_status_does_not_need_keys_or_network(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(control, "ROOT", Path(directory)), patch("sys.argv", ["control.py", "status", "--case", "003"]):
                with patch.object(runner, "credentials") as credentials, patch("subprocess.run") as request:
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        self.assertEqual(control.main(), 0)
                    status = json.loads(output.getvalue())
                    self.assertFalse(status["active"])
                    self.assertEqual(status["cases"]["003"]["status"], "not_started")
                    credentials.assert_not_called()
                    request.assert_not_called()

    def test_stop_marker_blocks_next_job_before_subprocess(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runner.write(root / "launcher_runs/stop_requested.json", {"requested": True})
            with patch.object(runner, "ROOT", root), patch("subprocess.run") as request:
                with self.assertRaises(runner.LaunchError):
                    runner.invoke("003", "next_job", None, None, {"jobs": {}})
                request.assert_not_called()

    def test_new_exploratory_policy_does_not_invent_old_calibration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("runner.py", "runner_003_continue.py", "source_manifest.json"):
                (root / name).write_text("fixture")
            with patch.object(control, "ROOT", root):
                control.register_exploratory_policy()
                path = root / "launcher_runs/003_Moore/continuation_policy.json"
                before = path.read_bytes()
                policy = json.loads(before)
                self.assertEqual(policy["reference_target"], 85)
                self.assertTrue(policy["weak_must_be_strictly_lower_than_reference"])
                self.assertEqual(policy["preserved_basis_hashes"], {})
                self.assertFalse(policy["scores_or_rubric_changed"])
                control.register_exploratory_policy()
                self.assertEqual(path.read_bytes(), before)

    def test_cli_argument_overrides_environment(self):
        with patch("sys.argv", ["control.py", "preflight", "--case", "004", "--codex-executable", "/explicit/codex"]):
            with patch.object(control, "preflight", return_value=0) as probe:
                self.assertEqual(control.main(), 0)
                self.assertEqual(probe.call_args.args[0].codex_executable, "/explicit/codex")


if __name__ == "__main__":
    unittest.main()
