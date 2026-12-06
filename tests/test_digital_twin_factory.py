"""Controlled breakdown scenarios for the restored physical model; no AI calls."""

import io
import unittest
from unittest.mock import patch

import simpy

from digital_twin.models import Manufacturer, factory_disaster
from digital_twin.telemetry import simulation_log


class FactoryBreakdownTests(unittest.TestCase):
    def setUp(self):
        simulation_log.clear()
        self.addCleanup(simulation_log.clear)
        self.stdout = patch("sys.stdout", new_callable=io.StringIO)
        self.stdout.start()
        self.addCleanup(self.stdout.stop)

    def create_factory(self, raw_units=80, unit_time=0.05, finished_units=0, capacity=float("inf")):
        env = simpy.Environment()
        raw = simpy.Container(env, init=raw_units)
        finished = simpy.Container(env, init=finished_units, capacity=capacity)
        dc = simpy.Container(env)
        factory = Manufacturer(env, "TestFactory", unit_time, raw, finished, dc)
        return env, factory, raw, finished, dc

    def schedule_breakdown(self, env, factory, start=1, duration=10):
        return env.process(factory_disaster(
            env, factory, start, duration,
            factory.rm_inv, factory.fg_inv, factory.dc_inv,
        ))

    def assert_time_balance(self, factory):
        metrics = factory.get_time_metrics()
        self.assertAlmostEqual(metrics["observed_days"], sum(
            metrics[key] for key in ("production_days", "starvation_days", "breakdown_days", "blocked_days")
        ))
        return metrics

    def completed_batches(self):
        return [(row["Time"], row["Quantity"]) for row in simulation_log if row["Event"] == "End Production"]

    def test_no_finished_units_are_released_during_breakdown(self):
        env, factory, raw, finished, _ = self.create_factory()
        self.schedule_breakdown(env, factory)
        env.run(until=10)
        self.assertTrue(factory.is_broken)
        self.assertEqual(finished.level, 0)
        self.assertEqual(raw.level + factory.wip_units + finished.level, 80)
        self.assertEqual(factory.remaining_processing_days, 3)
        self.assertEqual(factory.unit_time, 0.05)
        self.assertEqual(self.completed_batches(), [])
        metrics = self.assert_time_balance(factory)
        self.assertEqual(metrics["production_days"], 1)
        self.assertEqual(metrics["breakdown_days"], 9)
        self.assertEqual(metrics["utilization_pct"], 10)

    def test_repair_resumes_only_remaining_work_and_preserves_the_batch(self):
        env, factory, raw, finished, _ = self.create_factory()
        self.schedule_breakdown(env, factory)
        env.run(until=14.5)
        self.assertEqual(self.completed_batches(), [(14.0, 80)])
        self.assertEqual(raw.level + factory.wip_units + finished.level, 80)
        self.assertEqual(factory.wip_units, 0)
        metrics = self.assert_time_balance(factory)
        self.assertEqual(metrics["production_days"], 4)
        self.assertEqual(metrics["breakdown_days"], 10)
        self.assertEqual(metrics["starvation_days"], 0.5)

    def test_multiple_separate_breakdowns_preserve_completed_work(self):
        env, factory, _, finished, _ = self.create_factory(raw_units=10, unit_time=1)
        self.schedule_breakdown(env, factory, start=2, duration=3)
        self.schedule_breakdown(env, factory, start=7, duration=2)
        env.run(until=15.5)
        self.assertEqual(self.completed_batches(), [(15.0, 10)])
        self.assertEqual(finished.level, 10)
        metrics = self.assert_time_balance(factory)
        self.assertEqual(metrics["production_days"], 10)
        self.assertEqual(metrics["breakdown_days"], 5)

    def test_breakdown_at_completion_time_never_duplicates_the_batch(self):
        for start in (0, 4):
            with self.subTest(start=start):
                simulation_log.clear()
                env, factory, raw, finished, _ = self.create_factory()
                self.schedule_breakdown(env, factory, start=start, duration=2)
                env.run(until=7)
                self.assertEqual(finished.level, 80)
                self.assertEqual(raw.level + factory.wip_units, 0)
                self.assertEqual(sum(qty for _, qty in self.completed_batches()), 80)
                metrics = self.assert_time_balance(factory)
                self.assertEqual(metrics["production_days"], 4)
                self.assertEqual(metrics["breakdown_days"], 2)

    def test_interrupted_raw_material_wait_leaves_no_orphan_request(self):
        env, factory, raw, finished, _ = self.create_factory(raw_units=0)
        self.schedule_breakdown(env, factory, start=1, duration=2)
        env.run(until=2)
        self.assertEqual(len(raw.get_queue), 0)
        env.run(until=3.1)
        self.assertEqual(len(raw.get_queue), 1)
        raw.put(2)
        env.run(until=4)
        self.assertEqual(finished.level, 2)
        self.assertEqual(raw.level + factory.wip_units + finished.level, 2)
        self.assert_time_balance(factory)

    def test_material_delivered_during_breakdown_remains_in_raw_storage(self):
        env, factory, raw, finished, _ = self.create_factory(raw_units=0)
        self.schedule_breakdown(env, factory, start=1, duration=2)
        env.run(until=2)
        raw.put(2)
        env.run(until=2.5)
        self.assertEqual(raw.level, 2)
        self.assertEqual(factory.wip_units, 0)
        env.run(until=4)
        self.assertEqual(finished.level, 2)
        self.assert_time_balance(factory)

    def test_raw_transfer_at_breakdown_instant_is_not_lost(self):
        env, factory, raw, finished, _ = self.create_factory(raw_units=0)

        def coincident_events():
            yield env.timeout(1)
            raw.put(2)
            # Let the pending get trigger before interrupting its waiting process.
            yield env.timeout(0)
            factory.start_breakdown()
            yield env.timeout(2)
            factory.finish_repair()

        env.process(coincident_events())
        env.run(until=4)
        self.assertEqual(raw.level + factory.wip_units + finished.level, 2)
        self.assertEqual(finished.level, 2)
        self.assert_time_balance(factory)

    def test_horizon_during_starvation_reports_zero_utilization(self):
        env, factory, _, _, _ = self.create_factory(raw_units=0)
        env.run(until=10)
        metrics = self.assert_time_balance(factory)
        self.assertEqual(metrics["starvation_days"], 10)
        self.assertEqual(factory.total_idle_time, 10)
        self.assertEqual(metrics["utilization_pct"], 0)

    def test_metrics_include_partial_processing_and_are_read_only(self):
        env, factory, _, _, _ = self.create_factory()
        env.run(until=2)
        first = self.assert_time_balance(factory)
        self.assertEqual(first["production_days"], 2)
        self.assertEqual(first["utilization_pct"], 100)
        self.assertEqual(factory.remaining_processing_days, 2)
        self.assertEqual(first, factory.get_time_metrics())
        env.run(until=3)
        self.assertEqual(factory.get_time_metrics()["production_days"], 3)
        self.assertEqual(factory.remaining_processing_days, 1)

    def test_factory_created_after_day_zero_uses_its_observed_lifetime(self):
        env = simpy.Environment()
        env.run(until=5)
        raw, finished, dc = [simpy.Container(env) for _ in range(3)]
        factory = Manufacturer(env, "LateFactory", 0.05, raw, finished, dc)
        self.assertIsNone(factory.get_time_metrics()["utilization_pct"])
        env.run(until=8)
        self.assertEqual(factory.get_time_metrics()["observed_days"], 3)
        self.assertEqual(factory.total_idle_time, 3)

    def test_completed_batch_waiting_for_storage_is_not_productive_time(self):
        env, factory, _, finished, _ = self.create_factory(
            raw_units=2, unit_time=1, finished_units=2, capacity=2,
        )
        self.schedule_breakdown(env, factory, start=3, duration=2)
        env.run(until=4)
        self.assertEqual(len(finished.put_queue), 0)
        finished.get(2)
        env.run(until=4.5)
        self.assertEqual(finished.level, 0)
        self.assertEqual(factory.wip_units, 2)
        env.run(until=6)
        self.assertEqual(finished.level, 2)
        self.assertEqual(factory.wip_units, 0)
        self.assertEqual(self.completed_batches(), [(5.0, 2)])
        metrics = self.assert_time_balance(factory)
        self.assertEqual(metrics["production_days"], 2)
        self.assertEqual(metrics["blocked_days"], 1)
        self.assertEqual(metrics["breakdown_days"], 2)
        self.assertEqual(metrics["starvation_days"], 1)

    def test_finished_transfer_at_breakdown_instant_is_not_duplicated(self):
        env, factory, raw, finished, _ = self.create_factory(
            raw_units=2, unit_time=1, finished_units=2, capacity=2,
        )

        def coincident_events():
            yield env.timeout(3)
            finished.get(2)
            yield env.timeout(0)
            factory.start_breakdown()
            yield env.timeout(2)
            factory.finish_repair()

        env.process(coincident_events())
        env.run(until=6)
        self.assertEqual(finished.level, 2)
        self.assertEqual(raw.level + factory.wip_units, 0)
        self.assertEqual(sum(quantity for _, quantity in self.completed_batches()), 2)
        self.assert_time_balance(factory)

    def test_state_log_can_reconstruct_the_time_metrics(self):
        env, factory, _, _, _ = self.create_factory()
        self.schedule_breakdown(env, factory)
        env.run(until=14.5)
        transitions = [row for row in simulation_log if row["Event"] == "Factory Created"
                       or row["Event"].startswith("Factory State:")]
        days = dict.fromkeys(("PRODUCING", "STARVED", "DOWN", "BLOCKED"), 0.0)
        for index, row in enumerate(transitions):
            end = transitions[index + 1]["Time"] if index + 1 < len(transitions) else env.now
            days[row["Factory_State"]] += end - row["Time"]
        metrics = factory.get_time_metrics()
        for state, metric in (("PRODUCING", "production_days"), ("STARVED", "starvation_days"),
                              ("DOWN", "breakdown_days"), ("BLOCKED", "blocked_days")):
            self.assertEqual(days[state], metrics[metric])
        pauses = [row for row in simulation_log if row["Event"] == "Factory Process Paused"]
        self.assertEqual(pauses[0]["WIP_Units"], 80)
        self.assertEqual(pauses[0]["Remaining_Processing_Days"], 3)

    def test_invalid_processing_time_is_rejected(self):
        for value in (0, -1, float("inf"), float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.create_factory(unit_time=value)

    def test_invalid_breakdown_duration_is_rejected(self):
        for duration in (0, -1, float("inf"), float("nan")):
            with self.subTest(duration=duration):
                env, factory, _, _, _ = self.create_factory()
                self.schedule_breakdown(env, factory, duration=duration)
                with self.assertRaises(ValueError):
                    env.run(until=1)

    def test_overlapping_breakdown_and_repair_without_failure_are_rejected(self):
        env, factory, _, _, _ = self.create_factory()
        with self.assertRaises(ValueError):
            factory.finish_repair()
        env.run(until=0.5)
        factory.start_breakdown()
        with self.assertRaises(ValueError):
            factory.start_breakdown()


if __name__ == "__main__":
    unittest.main()
