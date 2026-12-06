"""Credential-free checks for the browser viewer and its process boundary."""

import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4
import zipfile

from web_demo_job import run_job
from web_demo_reporting import inventory_figure, nearby_events
from web_demo_runner import WebDemoRunner
from package_web_demo import ARCHIVE_NAMES, SOURCE_FILES, package_web_demo


class WebDemoTests(unittest.TestCase):
    def setUp(self):
        test_root = Path(__file__).resolve().parent
        self.root = test_root / f".tmp_web_demo_{uuid4().hex}"
        self.root.mkdir()
        self.addCleanup(self._remove_test_directory)
        self.runner = WebDemoRunner(self.root)

    def _remove_test_directory(self):
        test_root = Path(__file__).resolve().parent
        if self.root.parent != test_root or not self.root.name.startswith(".tmp_web_demo_"):
            raise AssertionError("Refusing to remove a path outside the test directory.")
        shutil.rmtree(self.root)

    def test_mas_start_keeps_key_out_of_command_and_allows_only_one_run(self):
        process = Mock()
        process.poll.return_value = None
        with patch("web_demo_runner.subprocess.Popen", return_value=process) as launch:
            session = self.runner.start(42, "mas", api_key="private-test-key")
            with self.assertRaisesRegex(RuntimeError, "already in progress"):
                self.runner.start(43, "mas", api_key="private-test-key")
        command = launch.call_args.args[0]
        self.assertIn("web_demo_job.py", " ".join(command))
        self.assertNotIn("private-test-key", " ".join(command))
        self.assertEqual(launch.call_args.kwargs["env"]["OPENAI_API_KEY"], "private-test-key")
        self.assertEqual(session.parent, self.runner.output_root)
        self.assertNotIn("private-test-key", (session / "activity.log").read_text())

    def test_baseline_removes_inherited_key_and_mas_requires_one(self):
        with self.assertRaisesRegex(ValueError, "API key"):
            self.runner.start(42, "mas")
        self.assertFalse(self.runner.output_root.exists())
        with patch.dict("os.environ", {"OPENAI_API_KEY": "inherited-secret"}):
            with patch("web_demo_runner.subprocess.Popen") as launch:
                self.runner.start(42, "baseline")
        self.assertNotIn("OPENAI_API_KEY", launch.call_args.kwargs["env"])

    def test_complete_run_exposes_events_but_failed_run_does_not(self):
        session = self.runner.output_root / "session_test"
        run = session / "mas_run_test"
        run.mkdir(parents=True)
        (session / "activity.log").write_text("Risk Agent started\n", encoding="utf-8")
        (run / "run_summary.json").write_text(json.dumps({"status": "complete", "seed": 42}),
                                               encoding="utf-8")
        (run / "ai_decisions_log.json").write_text(json.dumps([{"decision_id": "decision_0001"}]),
                                                  encoding="utf-8")
        (run / "simulation_events.json").write_text(json.dumps([{"Time": 50, "Event": "Simulation End"}]),
                                                    encoding="utf-8")
        snapshot = self.runner.snapshot(session)
        self.assertEqual(snapshot.status, "complete")
        self.assertEqual(len(snapshot.decisions), 1)
        self.assertEqual(len(snapshot.events), 1)
        self.assertIn("Risk Agent", snapshot.activity)

        (run / "run_summary.json").write_text(json.dumps({"status": "failed", "seed": 42}),
                                               encoding="utf-8")
        failed = self.runner.snapshot(session)
        self.assertEqual(failed.status, "failed")
        self.assertEqual(failed.events, [])

    def test_snapshot_rejects_paths_outside_demo_sessions(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            self.runner.snapshot(self.root)

    def test_mas_job_indexes_before_existing_main_and_baseline_skips_index(self):
        with patch("web_demo_job.subprocess.run", side_effect=[
                subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 0)]) as call:
            self.assertEqual(run_job(42, "mas", self.root), 0)
        self.assertIn("build_vector_db.py", " ".join(call.call_args_list[0].args[0]))
        self.assertIn("main.py", " ".join(call.call_args_list[1].args[0]))
        self.assertIn("--no-show", call.call_args_list[1].args[0])
        with patch("web_demo_job.subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as call:
            self.assertEqual(run_job(42, "baseline", self.root), 0)
        self.assertEqual(call.call_count, 1)
        self.assertIn("main.py", " ".join(call.call_args.args[0]))

    def test_index_failure_never_starts_simulation(self):
        with patch("web_demo_job.subprocess.run", return_value=subprocess.CompletedProcess([], 7)) as call:
            self.assertEqual(run_job(42, "mas", self.root), 7)
        self.assertEqual(call.call_count, 1)

    def test_decision_chart_and_events_are_descriptive(self):
        events = [
            {"Time": 15.5, "RM_Stock": 40, "Factory_Stock": 30, "DC_Stock": 20,
             "Event": "Customer Demand", "Quantity": 8},
            {"Time": 16.2, "RM_Stock": 40, "Factory_Stock": 25, "DC_Stock": 0,
             "Event": "STOCKOUT", "Quantity": 5},
        ]
        decision = {"day": 16, "tool_used": "maintain_current_policy"}
        figure = inventory_figure(events, decision)
        self.assertGreaterEqual(len(figure.axes[0].lines), 5)
        self.assertEqual(nearby_events(events, decision), [
            {"Day": 16.2, "Event": "STOCKOUT", "Units": 5}])

    def test_deployment_package_has_only_whitelisted_source(self):
        self.assertIn("web_demo_app.py", SOURCE_FILES)
        self.assertTrue(all(".env" not in name or name == ".env.example" for name in SOURCE_FILES))
        self.assertTrue(all("outputs/" not in name and "chroma_db/" not in name
                            for name in SOURCE_FILES))
        destination = self.root / "web_deploy.zip"
        package_web_demo(destination)
        with zipfile.ZipFile(destination) as archive:
            names = archive.namelist()
        expected_names = {
            f"supply_chain_web_demo/{ARCHIVE_NAMES.get(name, name)}"
            for name in SOURCE_FILES
        }
        self.assertEqual(set(names), expected_names)
        with self.assertRaises(FileExistsError):
            package_web_demo(destination)


if __name__ == "__main__":
    unittest.main()
