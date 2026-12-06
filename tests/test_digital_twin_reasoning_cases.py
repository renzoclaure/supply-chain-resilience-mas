"""Verify reference facts behind the bounded human reasoning-review cases.

These tests exercise the original physical entities, not a second simulator.
Passing is evidence about the reference facts, NOT measured LLM accuracy.
See docs/REASONING_CASES.md for the separate human evaluation protocol.
"""

import io
import unittest
from unittest.mock import Mock, patch

import simpy

from ai_layer.twin_interface import TwinInterface
from digital_twin.models import Customer, DistributionCenter, Manufacturer, Supplier
from digital_twin.telemetry import calculate_service_metrics, simulation_log


class ReasoningReferenceTests(unittest.TestCase):
    def setUp(self):
        simulation_log.clear()
        self.addCleanup(simulation_log.clear)
        quiet = patch("sys.stdout", new_callable=io.StringIO)
        quiet.start()
        self.addCleanup(quiet.stop)

    def network(self, *, raw_units=0, finished_units=100, dc_units=1, threshold=0):
        env = simpy.Environment()
        raw = simpy.Container(env, init=raw_units)
        fg = simpy.Container(env, init=finished_units)
        stock = simpy.Container(env, init=dc_units, capacity=100)
        dc = DistributionCenter(env, fg, raw, stock, threshold, 100, 60)
        factory = Manufacturer(env, "ReferenceFactory", 0.05, raw, fg, stock)
        return env, TwinInterface(factory, dc, [], simulation_log)

    def test_rc01_travel_is_measured_from_departure_not_batch_completion(self):
        for expedited, field in ((False, "normal_travel_days"), (True, "expedited_travel_days")):
            with self.subTest(expedited=expedited):
                env, interface = self.network(finished_units=16)
                env.run(until=0.5)  # Deliberate waiting before departure.
                travel = interface.snapshot()["transport_rules"][field]
                shipment = env.process(interface.dc.emergency_dispatch(16, expedited))
                env.run(until=0.5 + travel - 0.01)
                self.assertEqual(interface.dc.dc_inventory.level, 1)
                self.assertEqual(interface.dc.in_transit_units, 16)
                env.run(until=0.5 + travel + 0.01)
                self.assertEqual(interface.dc.dc_inventory.level, 17)
                self.assertEqual(shipment.value["status"], "arrived")
                self.assertEqual(simulation_log[-1]["Time"], 0.5 + travel)

    def test_rc02_wip_completion_does_not_rebuild_raw_material(self):
        env, interface = self.network(raw_units=45, finished_units=0, dc_units=90)
        env.run(until=0.1)
        observed = interface.snapshot()
        self.assertEqual((observed["wip_units"], observed["available_raw_material"]), (45, 0))
        # No suppliers in this controlled case: nothing replenishes raw stock.
        env.run(until=2.3)
        observed = interface.snapshot()
        self.assertEqual((observed["factory_finished_goods"], observed["available_raw_material"]), (45, 0))
        self.assertEqual(observed["factory_state"], "STARVED")

    def test_rc03_truck_capacity_is_not_a_single_vehicle_fleet(self):
        env, interface = self.network()
        for _ in range(2):
            env.process(interface.dc.emergency_dispatch(40, False))
        env.run(until=0.1)
        self.assertEqual(interface.dc.in_transit_units, 80)
        self.assertGreater(interface.dc.in_transit_units, interface.dc.truck_capacity)
        self.assertLessEqual(interface.dc.inventory_position, interface.dc.S)

    def test_rc04_lower_delivery_quantity_does_not_drain_idle_stock_or_change_interval(self):
        env = simpy.Environment()
        raw, fg, stock = simpy.Container(env, init=60), simpy.Container(env), simpy.Container(env)
        rng = Mock()
        rng.triangular.return_value = 2.0
        supplier = Supplier(env, "Alpha", 15, 3, raw, fg, stock, rng=rng)
        env.run(until=0.1)
        supplier.rate = 5
        self.assertEqual(raw.level, 60)
        env.run(until=4.1)
        self.assertEqual(raw.level, 70)  # Two smaller deliveries; no consuming process.
        deliveries = [row for row in simulation_log if row["Event"] == "Delivery Supplier Alpha"]
        self.assertEqual([row["Time"] for row in deliveries], [2.0, 4.0])
        self.assertEqual([row["Quantity"] for row in deliveries], [5, 5])
        self.assertTrue(all(call.kwargs == {"low": 2, "high": 5, "mode": 3}
                            for call in rng.triangular.call_args_list))

    def test_rc06_later_stock_does_not_recover_a_lost_sale(self):
        env, interface = self.network(finished_units=0, dc_units=0)
        arrivals, quantities = Mock(), Mock()
        arrivals.expovariate.side_effect = [0.1, 100.0]
        quantities.triangular.return_value = 10
        Customer(env, interface.dc.dc_inventory, interface.factory.rm_inv, interface.factory.fg_inv,
                 arrival_rng=arrivals, quantity_rng=quantities)
        env.run(until=0.2)
        interface.dc.dc_inventory.put(10)
        env.run(until=0.3)
        metrics = calculate_service_metrics(simulation_log)
        self.assertEqual((metrics["demand_units"], metrics["lost_units"], metrics["fulfilled_units"]), (10, 10, 0))
        self.assertEqual(interface.dc.dc_inventory.level, 10)

    def test_maintaining_policy_does_not_disable_automatic_dc_replenishment(self):
        env, interface = self.network(finished_units=30, dc_units=0, threshold=60)
        env.run(until=0.1)
        self.assertEqual(interface.dc.in_transit_units, 30)
        self.assertEqual(interface.history, [])  # No AI action was proposed.
        env.run(until=1.1)
        self.assertEqual(interface.dc.dc_inventory.level, 30)


if __name__ == "__main__":
    unittest.main()
