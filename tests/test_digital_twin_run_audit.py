"""Run-status and timing evidence using temporary files and no API calls."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import simpy

from run_audit import RunAudit


class RunAuditTests(unittest.TestCase):
    def setUp(self):
        test_root = Path(__file__).resolve().parent
        temporary = tempfile.TemporaryDirectory(prefix=".tmp_run_audit_", dir=test_root)
        self.output = Path(temporary.name)
        self.assertEqual(self.output.resolve().parent, test_root)
        self.addCleanup(temporary.cleanup)

    def read_summary(self):
        return json.loads((self.output / "run_summary.json").read_text(encoding="utf-8"))

    def test_complete_run_has_final_metrics_and_separate_cycle_time(self):
        env = simpy.Environment()
        service = {"demand_units": 0, "fill_rate_pct": None}
        with RunAudit(self.output, 42, 2) as audit:
            audit.env = env
            self.assertEqual(self.read_summary()["status"], "running")
            with audit.cognitive_cycle(0) as cycle:
                self.assertEqual(self.read_summary()["cognitive_cycles"][0]["status"], "running")
            cycle["decision_id"] = "decision_0001"
            env.run(until=2)
            audit.set_metrics(service=service, factory={"observed_days": 2})
            service["demand_units"] = 99  # Final evidence is copied, not aliased.
        result = self.read_summary()
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["simulated_until_day"], 2)
        self.assertEqual(result["metrics"]["service"]["demand_units"], 0)
        self.assertIsNone(result["metrics"]["service"]["fill_rate_pct"])
        self.assertEqual(result["cognitive_cycles"][0]["decision_id"], "decision_0001")
        self.assertGreaterEqual(result["wall_time_seconds"], result["cognitive_cycles"][0]["wall_time_seconds"])
        self.assertIsNotNone(result["finished_at_utc"])
        self.assertFalse((self.output / "run_summary.tmp").exists())

    def test_cognitive_failure_is_retained_without_secret_or_partial_kpis(self):
        error = RuntimeError("secret-key and private provider response must not be saved")
        error.status_code = 413
        env = simpy.Environment()
        with self.assertRaises(RuntimeError) as raised:
            with RunAudit(self.output, 42, 50) as audit:
                audit.env = env
                env.run(until=16)
                with audit.cognitive_cycle(16):
                    raise error
        self.assertIs(raised.exception, error)
        result = self.read_summary()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["simulated_until_day"], 16)
        self.assertIsNone(result["metrics"])
        self.assertEqual(result["error"], {"type": "RuntimeError", "stage": "cognitive_cycle", "http_status": 413})
        self.assertEqual(result["cognitive_cycles"][0]["status"], "failed")
        self.assertNotIn("secret-key", json.dumps(result))

    def test_startup_failure_does_not_claim_zero_days_or_completion(self):
        with self.assertRaises(ImportError):
            with RunAudit(self.output, 42, 50):
                raise ImportError("Controlled initialization error")
        result = self.read_summary()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["stage"], "startup")
        self.assertIsNone(result["simulated_until_day"])
        self.assertEqual(result["cognitive_cycles"], [])

    def test_ctrl_c_is_interrupted_not_complete(self):
        with self.assertRaises(KeyboardInterrupt):
            with RunAudit(self.output, 42, 50) as audit:
                with audit.cognitive_cycle(16):
                    raise KeyboardInterrupt()
        result = self.read_summary()
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["cognitive_cycles"][0]["status"], "interrupted")
        self.assertIsNone(result["metrics"])

    def test_normal_return_before_horizon_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "exact horizon"):
            with RunAudit(self.output, 42, 50) as audit:
                audit.env = simpy.Environment()
                audit.env.run(until=25)
                audit.set_metrics(service={}, factory={})
        self.assertEqual(self.read_summary()["status"], "failed")
        self.assertIsNone(self.read_summary()["metrics"])

    def test_export_failure_at_horizon_does_not_publish_complete_metrics(self):
        with self.assertRaises(OSError):
            with RunAudit(self.output, 42, 50) as audit:
                audit.env = simpy.Environment()
                audit.env.run(until=50)
                audit.set_metrics(service={"fill_rate_pct": 100}, factory={})
                audit.checkpoint("exports")
                raise OSError("Controlled export failure")
        result = self.read_summary()
        self.assertEqual(result["simulated_until_day"], 50)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["error"]["stage"], "exports")
        self.assertIsNone(result["metrics"])

    def test_no_metrics_at_horizon_is_not_a_complete_result(self):
        with self.assertRaises(RuntimeError):
            with RunAudit(self.output, 42, 1) as audit:
                audit.env = simpy.Environment()
                audit.env.run(until=1)
        self.assertEqual(self.read_summary()["status"], "failed")

    def test_auditing_never_advances_the_simulation_clock(self):
        env = simpy.Environment()
        # Known timer values demonstrate a positive wall duration at virtual day 0.
        with patch("run_audit.perf_counter", side_effect=range(100)):
            with RunAudit(self.output, 42, 0) as audit:
                audit.env = env
                with audit.cognitive_cycle(0):
                    pass
                audit.set_metrics(service={}, factory={})
        result = self.read_summary()
        self.assertEqual(env.now, 0)
        self.assertGreater(result["wall_time_seconds"], 0)
        self.assertGreater(result["cognitive_cycles"][0]["wall_time_seconds"], 0)


if __name__ == "__main__":
    unittest.main()
