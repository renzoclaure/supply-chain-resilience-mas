"""Repeatable physical inputs under different inventory policies; no AI calls."""

import contextlib
import io
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, mock_open, patch

import simpy

from digital_twin.models import Customer, DistributionCenter, Manufacturer, Supplier
from digital_twin.randomness import create_random_streams
from digital_twin.telemetry import export_run_metadata, simulation_log


class ReproducibilityTests(unittest.TestCase):
    def tearDown(self):
        simulation_log.clear()

    def run_physical_scenario(self, seed, intervene=False):
        simulation_log.clear()
        streams = create_random_streams(seed)
        env = simpy.Environment()
        raw, fg = simpy.Container(env, init=80), simpy.Container(env, init=40)
        dc = simpy.Container(env, init=60, capacity=100)
        with contextlib.redirect_stdout(io.StringIO()):
            manager = DistributionCenter(env, fg, raw, dc, 60, 100, 60)
            alpha = Supplier(env, "Alpha", 15, 3, raw, fg, dc, rng=streams["supplier_alpha"])
            Supplier(env, "Beta", 30, 7, raw, fg, dc, rng=streams["supplier_beta"])
            Manufacturer(env, "TestFactory", 0.05, raw, fg, dc)
            Customer(env, dc, raw, fg, arrival_rng=streams["customer_arrivals"],
                     quantity_rng=streams["customer_quantities"])

            def change_policy():
                yield env.timeout(5)
                alpha.rate = 0
                manager.s = 20
                yield env.timeout(5)
                alpha.rate = 25
                yield from manager.emergency_dispatch(20, expedited=True)

            if intervene:
                env.process(change_policy())
            env.run(until=50)
        return list(simulation_log)

    def test_same_seed_reproduces_the_physical_event_trace(self):
        self.assertEqual(self.run_physical_scenario(42), self.run_physical_scenario(42))

    def test_different_seed_changes_demand(self):
        first = [row for row in self.run_physical_scenario(42) if row["Event"] == "Customer Demand"]
        second = [row for row in self.run_physical_scenario(43) if row["Event"] == "Customer Demand"]
        self.assertNotEqual([(r["Time"], r["Quantity"]) for r in first],
                            [(r["Time"], r["Quantity"]) for r in second])

    def test_policy_changes_do_not_change_demand_or_supplier_arrival_times(self):
        reference = self.run_physical_scenario(42)
        changed = self.run_physical_scenario(42, intervene=True)
        self.assertNotEqual(reference, changed)
        self.assertTrue(any(row["Event"] == "Delivery Supplier Alpha" and row["Quantity"] == 0
                            for row in changed))
        for event in ("Customer Demand", "Delivery Supplier Alpha", "Delivery Supplier Beta"):
            with self.subTest(event=event):
                def external_inputs(rows):
                    return [(row["Time"], row["Quantity"] if event == "Customer Demand" else None)
                            for row in rows if row["Event"] == event]
                self.assertEqual(external_inputs(reference), external_inputs(changed))

    def test_extra_supplier_draws_do_not_change_customer_streams(self):
        streams, reference = create_random_streams(42), create_random_streams(42)
        for _ in range(100):
            streams["supplier_alpha"].random()
        self.assertEqual([streams["customer_arrivals"].random() for _ in range(20)],
                         [reference["customer_arrivals"].random() for _ in range(20)])

    def test_triangular_parameters_match_the_documented_bounds_and_mode(self):
        env = simpy.Environment()
        raw, fg, dc = [simpy.Container(env, init=100) for _ in range(3)]
        delivery_rng = Mock(triangular=Mock(return_value=3))
        demand_rng = Mock(triangular=Mock(return_value=18))
        Supplier(env, "Alpha", 15, 3, raw, fg, dc, rng=delivery_rng)
        Customer(env, dc, raw, fg, arrival_rng=Mock(expovariate=Mock(return_value=1)), quantity_rng=demand_rng)
        env.run(until=1.5)
        delivery_rng.triangular.assert_called_once_with(low=2, high=5, mode=3)
        demand_rng.triangular.assert_called_once_with(low=10, high=25, mode=18)

    def test_invalid_supplier_quantity_preserves_the_previous_setting(self):
        env = simpy.Environment()
        raw, fg, dc = [simpy.Container(env) for _ in range(3)]
        supplier = Supplier(env, "Alpha", 15, 3, raw, fg, dc)
        for value in (-1, 2.5, float("inf"), True):
            with self.assertRaises(ValueError):
                supplier.rate = value
            self.assertEqual(supplier.rate, 15)

    def test_cli_parses_seed_without_loading_agents(self):
        main_path = Path(__file__).resolve().parents[1] / "main.py"
        with patch.dict("sys.modules", {"ai_layer.agents": None}):
            namespace = runpy.run_path(str(main_path), run_name="cli_test")
            self.assertEqual(namespace["parse_arguments"](["--seed", "123"] ).seed, 123)
            self.assertEqual(namespace["parse_arguments"]([]).seed, 42)

    def test_metadata_records_seed_parameters_and_source_identity(self):
        output = mock_open()
        with patch("digital_twin.telemetry.open", output):
            export_run_metadata("not-written.json", 42, {"SIM_DAYS": 50})
        contents = "".join(call.args[0] for call in output().write.call_args_list)
        metadata = json.loads(contents)
        self.assertEqual(metadata["seed"], 42)
        self.assertEqual(metadata["parameters"], {"SIM_DAYS": 50})
        self.assertEqual(len(metadata["random_streams"]), 4)
        self.assertTrue(all(len(value) == 64 for value in metadata["source_sha256"].values()))


if __name__ == "__main__":
    unittest.main()
