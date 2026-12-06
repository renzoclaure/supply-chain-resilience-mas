"""Predeclared A/B measurements and orchestration; no live language models."""

from contextlib import redirect_stdout
from copy import deepcopy
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from experiments.ab import main as ab_main, run_batch, run_one
from experiments.metrics import calculate_outcomes, paired_differences, service_recovery, verify_pair
from experiments.protocol import make_plan
from experiments.reporting import describe, read_json, write_json
from digital_twin.telemetry import calculate_service_metrics

PARAMETERS = {"SIM_DAYS": 8, "DISASTER_START": 0, "DISASTER_DURATION": 1,
              "COST_PER_LOST_SALE": 100, "EXPEDITE_SHIPPING_COST": 2000}
MEASUREMENT = {"rolling_window_days": 2, "service_target_pct": 95, "sustained_observations": 2}


def events_for(orders, *, extras=()):
    events = []
    for time, demand, fulfilled in orders:
        events.append({"Time": time, "Event": "Customer Demand", "Quantity": demand})
        if fulfilled:
            events.append({"Time": time, "Event": "Successful Sale", "Quantity": fulfilled})
        if demand > fulfilled:
            events.append({"Time": time, "Event": "STOCKOUT", "Quantity": demand - fulfilled})
    events.extend(extras)
    events.sort(key=lambda row: row["Time"])
    events.append({"Time": PARAMETERS["SIM_DAYS"], "Event": "Simulation End", "Quantity": 0})
    return events


def run_record(treatment, events, *, seed=100):
    return {"events": events,
            "metadata": {"seed": seed, "parameters": dict(PARAMETERS), "random_stream_version": "test-v1",
                         "random_streams": ["customer"], "source_sha256": {"models.py": "same-test-code"}},
            "summary": {"seed": seed, "treatment": treatment, "status": "complete", "simulated_until_day": 8,
                        "dependency_versions": {"simpy": "test-version"}, "wall_time_seconds": 1.0,
                        "metrics": {"service": calculate_service_metrics(events)}}}


class ABMetricsTests(unittest.TestCase):
    def test_recovery_requires_breach_and_sustained_service_not_just_repair(self):
        events = events_for([(0.5, 10, 0), (2.5, 10, 10), (3.5, 10, 10)])
        result = service_recovery(events, PARAMETERS, MEASUREMENT)
        self.assertEqual(result["first_breach_day"], 2)
        self.assertEqual(result["confirmation_day"], 4)
        self.assertEqual(result["recovery_days_from_disruption"], 4)
        self.assertNotEqual(result["confirmation_day"], PARAMETERS["DISASTER_DURATION"])

    def test_no_demand_resets_confirmation_streak(self):
        events = events_for([(0.5, 10, 0), (1.5, 10, 10), (4.5, 10, 10), (5.5, 10, 10)])
        result = service_recovery(events, PARAMETERS, MEASUREMENT)
        self.assertEqual(result["confirmation_day"], 6)

    def test_recovery_cannot_be_confirmed_before_repair(self):
        parameters = {**PARAMETERS, "DISASTER_DURATION": 6}
        events = events_for([(0.5, 10, 0), (2.5, 10, 10), (4.5, 10, 10), (6.5, 10, 10)])
        self.assertEqual(service_recovery(events, parameters, MEASUREMENT)["confirmation_day"], 7)

    def test_nonrecovery_is_not_zero_and_no_breach_is_separate(self):
        for orders, status in (([(0.5, 10, 0), (6.5, 10, 0)], "not_recovered_by_horizon"),
                               ([(2.5, 10, 10)], "no_observed_breach"), ([], "not_assessable")):
            with self.subTest(status=status):
                result = service_recovery(events_for(orders), PARAMETERS, MEASUREMENT)
                self.assertEqual(result["status"], status)
                self.assertIsNone(result["recovery_days_from_disruption"])

    def test_later_breach_is_reported_after_first_recovery(self):
        result = service_recovery(events_for([(0.5, 10, 0), (2.5, 10, 10), (3.5, 10, 10), (5.5, 10, 0)]), PARAMETERS, MEASUREMENT)
        self.assertEqual(result["confirmation_day"], 4)
        self.assertTrue(result["later_breach_observed"])

    def test_cost_charges_expedited_departure_once_not_arrival_or_rejection(self):
        extras = [{"Time": 1, "Event": "EMERGENCY IN TRANSIT (5u)", "Quantity": 5,
                   "Shipment_Details": {"expedited": True}},
                  {"Time": 1.5, "Event": "EMERGENCY ARRIVED AT DC", "Quantity": 5,
                   "Shipment_Details": {"expedited": True}},
                  {"Time": 2, "Event": "Shipment Rejected", "Quantity": 0,
                   "Shipment_Details": {"expedited": True}}]
        result = calculate_outcomes(events_for([(0.5, 10, 0)], extras=extras), PARAMETERS, MEASUREMENT)
        self.assertEqual(result["partial_cost"]["partial_cost_proxy_usd"], 3000)
        self.assertEqual(result["partial_cost"]["expedited_departures"], 1)
        self.assertIsNone(result["bullwhip_ratio"])

    def test_incomplete_events_and_inconsistent_demand_are_rejected(self):
        events = events_for([(0.5, 10, 8)])
        with self.assertRaises(ValueError):
            calculate_outcomes(events[:-1], PARAMETERS, MEASUREMENT)
        events[0]["Quantity"] = 20
        with self.assertRaises(ValueError):
            calculate_outcomes(events, PARAMETERS, MEASUREMENT)

    def test_pair_requires_equal_exogenous_inputs_not_equal_supplier_quantities(self):
        baseline = run_record("baseline", events_for([(0.5, 10, 0)], extras=[
            {"Time": 1, "Event": "Delivery Supplier Alpha", "Quantity": 15}]))
        mas = run_record("mas", events_for([(0.5, 10, 5)], extras=[
            {"Time": 1, "Event": "Delivery Supplier Alpha", "Quantity": 45}]))
        verify_pair(baseline, mas)
        for change in ("time", "seed", "source", "status"):
            altered = deepcopy(mas)
            if change == "time":
                altered["events"][0]["Time"] = 0.6
            elif change == "seed":
                altered["metadata"]["seed"] = 101
            elif change == "source":
                altered["metadata"]["source_sha256"] = {}
            else:
                altered["summary"]["status"] = "failed"
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_pair(baseline, altered)

    def test_differences_have_explicit_direction_and_no_censored_recovery_mean(self):
        baseline = calculate_outcomes(events_for([(0.5, 10, 0)]), PARAMETERS, MEASUREMENT)
        mas = calculate_outcomes(events_for([(0.5, 10, 10)]), PARAMETERS, MEASUREMENT)
        result = paired_differences(baseline, mas)
        self.assertEqual(result["lost_units"], -10)
        self.assertEqual(result["fill_rate_percentage_points"], 100)
        self.assertIsNone(result["recovery_days_recovered_pairs_only"])
        self.assertEqual(describe([None, None])["n"], 0)
        self.assertIsNone(describe([1])["sample_sd"])


class ABRunnerTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        temporary = tempfile.TemporaryDirectory(prefix=".tmp_ab_", dir=root)
        self.output = Path(temporary.name)
        self.assertEqual(self.output.resolve().parent, root)
        self.addCleanup(temporary.cleanup)
        quiet = redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)

    def fake_run(self, seed, treatment, output_root):
        directory = Path(output_root) / "run_test"
        directory.mkdir(parents=True)
        record = run_record(treatment, events_for([(0.5, 10, 8)]), seed=seed)
        for filename, key in (("run_summary.json", "summary"), ("run_metadata.json", "metadata"), ("simulation_events.json", "events")):
            write_json(directory / filename, record[key])
        write_json(directory / "ai_decisions_log.json", [])
        return directory

    def test_default_plan_is_bounded_and_pair_order_is_prespecified(self):
        plan = make_plan()
        self.assertEqual(len(plan["runs"]), 22)
        self.assertEqual([row["treatment"] for row in plan["runs"][:4]], ["baseline", "mas", "mas", "baseline"])
        self.assertEqual([row["replicate"] for row in plan["runs"][-2:]], [2, 3])
        with self.assertRaises(ValueError):
            make_plan([100, 100])

    def test_each_replicate_uses_an_isolated_noninteractive_process(self):
        result = self.output / "baseline_run_test"
        result.mkdir()
        with patch("experiments.ab.subprocess.run") as run:
            self.assertEqual(run_one(42, "baseline", self.output), result)
        command = run.call_args.args[0]
        self.assertEqual(command[0], __import__("sys").executable)
        self.assertIn(str(Path(__file__).resolve().parents[1] / "main.py"), command)
        self.assertEqual(command[-1], "--no-show")
        self.assertIn("baseline", command)
        self.assertTrue(run.call_args.kwargs["check"])

    def test_isolated_replicate_requires_exactly_one_result_directory(self):
        with patch("experiments.ab.subprocess.run"):
            with self.assertRaisesRegex(RuntimeError, "exactly one"):
                run_one(42, "baseline", self.output)

    def test_mismatched_pair_stops_before_later_seeds(self):
        def mismatched_run(seed, treatment, output_root):
            directory = self.fake_run(seed, treatment, output_root)
            if treatment == "mas":
                metadata = read_json(directory / "run_metadata.json")
                metadata["random_stream_version"] = "different-version"
                write_json(directory / "run_metadata.json", metadata)
            return directory

        with patch("experiments.ab.run_one", side_effect=mismatched_run) as run:
            directory = run_batch([100, 101], mode="paired", allow_api=True, output_root=self.output)
        self.assertEqual(run.call_count, 2)
        manifest = read_json(directory / "experiment_manifest.json")
        self.assertEqual(manifest["status"], "failed")
        self.assertEqual(manifest["runs"][1]["status"], "failed")
        self.assertEqual(read_json(directory / "comparison.json")["verified_pairs"], 0)

    def test_plan_and_missing_api_authorization_cannot_call_a_model(self):
        with patch("experiments.ab.run_one") as run:
            self.assertEqual(ab_main(["--mode", "plan"]), 0)
            with self.assertRaises(SystemExit):
                ab_main(["--mode", "paired"])
            with self.assertRaises(ValueError):
                run_batch([100], mode="paired", output_root=self.output)
        run.assert_not_called()
        self.assertEqual(list(self.output.iterdir()), [])

    def test_successful_pairs_are_verified_and_repeats_not_counted_as_extra_pairs(self):
        with patch("experiments.ab.run_one", side_effect=self.fake_run):
            directory = run_batch([100, 101], mode="paired", allow_api=True, output_root=self.output)
        report = read_json(directory / "comparison.json")
        self.assertEqual(report["complete_runs"], 6)
        self.assertEqual(report["verified_pairs"], 2)
        self.assertEqual(report["paired_descriptive_statistics"]["lost_units"]["n"], 2)
        self.assertEqual(report["paired_descriptive_statistics"]["lost_units"]["mean"], 0)

    def test_first_failure_stops_remaining_runs_without_automatic_replacement(self):
        with patch("experiments.ab.run_one", side_effect=RuntimeError("private error")) as run:
            directory = run_batch([100, 101], mode="paired", allow_api=True, output_root=self.output)
        run.assert_called_once()
        manifest = read_json(directory / "experiment_manifest.json")
        self.assertEqual(manifest["status"], "failed")
        self.assertEqual(manifest["runs"][0]["status"], "failed")
        self.assertTrue(all(row["status"] == "not_started" for row in manifest["runs"][1:]))
        self.assertNotIn("private error", str(manifest))

    def test_changed_source_stops_before_first_run(self):
        with patch("experiments.ab.source_fingerprints", side_effect=[{"source": "a"}, {"source": "b"}]), \
                patch("experiments.ab.run_one") as run:
            directory = run_batch([100], mode="baseline", output_root=self.output)
        run.assert_not_called()
        self.assertEqual(read_json(directory / "experiment_manifest.json")["status"], "failed")

    def test_baseline_mode_never_schedules_mas_replicates(self):
        with patch("experiments.ab.run_one", side_effect=self.fake_run) as run:
            directory = run_batch([100], mode="baseline", output_root=self.output)
        self.assertEqual(run.call_args.args[1], "baseline")
        self.assertEqual(read_json(directory / "comparison.json")["verified_pairs"], 0)

    def test_relative_output_root_is_normalized_for_child_results(self):
        relative_output = self.output.relative_to(Path.cwd())
        with patch("experiments.ab.run_one", side_effect=self.fake_run):
            directory = run_batch([100], mode="baseline", output_root=relative_output)
        self.assertTrue(directory.is_absolute())
        manifest = read_json(directory / "experiment_manifest.json")
        self.assertFalse(Path(manifest["runs"][0]["run_directory"]).is_absolute())


if __name__ == "__main__":
    unittest.main()
