"""Deterministic service tests for the original digital twin; no API required."""

import unittest
from unittest.mock import Mock

import simpy

from digital_twin.models import Customer
from digital_twin.telemetry import calculate_service_metrics, simulation_log


class CustomerServiceTests(unittest.TestCase):
    def setUp(self):
        simulation_log.clear()
        self.addCleanup(simulation_log.clear)

    def observe_one_order(self, stock, demand):
        env = simpy.Environment()
        dc = simpy.Container(env, init=stock, capacity=100)
        raw = simpy.Container(env)
        finished = simpy.Container(env)
        Customer(env, dc, raw, finished,
                 arrival_rng=Mock(expovariate=Mock(return_value=1)),
                 quantity_rng=Mock(triangular=Mock(return_value=demand)))
        env.run(until=1.5)
        return dc, calculate_service_metrics(simulation_log)

    def test_partial_order_records_only_the_unfulfilled_remainder_as_lost(self):
        dc, metrics = self.observe_one_order(stock=4, demand=10)
        self.assertEqual(dc.level, 0)
        self.assertEqual(metrics, {
            "demand_units": 10, "fulfilled_units": 4,
            "lost_units": 6, "fill_rate_pct": 40.0,
        })
        losses = [row["Quantity"] for row in simulation_log if row["Event"] == "STOCKOUT"]
        self.assertEqual(losses, [6])

    def test_fully_fulfilled_order_has_no_stockout(self):
        dc, metrics = self.observe_one_order(stock=15, demand=10)
        self.assertEqual(dc.level, 5)
        self.assertEqual(metrics["fill_rate_pct"], 100)
        self.assertEqual(metrics["lost_units"], 0)
        self.assertFalse(any(row["Event"] == "STOCKOUT" for row in simulation_log))

    def test_empty_dc_loses_the_entire_order(self):
        _, metrics = self.observe_one_order(stock=0, demand=10)
        self.assertEqual(metrics["fulfilled_units"], 0)
        self.assertEqual(metrics["lost_units"], 10)
        self.assertEqual(metrics["fill_rate_pct"], 0)

    def test_no_demand_has_undefined_fill_rate(self):
        self.assertIsNone(calculate_service_metrics([])["fill_rate_pct"])

    def test_incomplete_or_historical_sales_ledger_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Demand must equal"):
            calculate_service_metrics([{"Event": "STOCKOUT", "Quantity": 10}])


if __name__ == "__main__":
    unittest.main()
