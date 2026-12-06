"""Physical shipment limits, reservations, and malformed-action regression tests."""

import io
import unittest
from unittest.mock import patch

import simpy

from digital_twin.models import DistributionCenter
from digital_twin.telemetry import simulation_log


class TransportTests(unittest.TestCase):
    def setUp(self):
        simulation_log.clear()
        self.addCleanup(simulation_log.clear)
        quiet = patch("sys.stdout", new_callable=io.StringIO)
        quiet.start()
        self.addCleanup(quiet.stop)

    def network(self, finished=100, dc_stock=1, threshold=0):
        env = simpy.Environment()
        fg = simpy.Container(env, init=finished)
        raw = simpy.Container(env)
        dc = simpy.Container(env, init=dc_stock, capacity=100)
        manager = DistributionCenter(env, fg, raw, dc, threshold, 100, 60)
        return env, fg, dc, manager

    def test_emergency_respects_truck_capacity(self):
        env, fg, dc, manager = self.network()
        shipment = env.process(manager.emergency_dispatch(80))
        env.run(until=0.25)
        self.assertEqual(manager.in_transit_units, 60)
        self.assertEqual(fg.level, 40)
        self.assertEqual(fg.level + dc.level + manager.in_transit_units, 101)
        env.run(until=1.25)
        self.assertEqual(dc.level, 61)
        self.assertEqual(shipment.value["dispatched_units"], 60)
        departure = next(row for row in simulation_log if "EMERGENCY IN TRANSIT" in row["Event"])
        self.assertEqual(departure["Shipment_Details"]["status"], "reduced")

    def test_destination_reservation_limits_quantity_before_departure(self):
        env, fg, dc, manager = self.network(dc_stock=90)
        env.process(manager.emergency_dispatch(80))
        env.run(until=0.25)
        self.assertEqual(manager.in_transit_units, 10)
        self.assertEqual(manager.inventory_position, 100)
        env.run(until=1.25)
        self.assertEqual(dc.level, 100)
        self.assertEqual(fg.level, 90)
        self.assertEqual(len(dc.put_queue), 0)

    def test_simultaneous_requests_cannot_reserve_the_same_destination_space(self):
        env, fg, dc, manager = self.network(dc_stock=30)
        shipments = [env.process(manager.emergency_dispatch(40)) for _ in range(3)]
        env.run(until=0.25)
        self.assertEqual(manager.in_transit_units, 70)
        self.assertEqual(fg.level, 30)
        self.assertEqual(manager.inventory_position, 100)
        env.run(until=1.25)
        self.assertEqual([s.value["dispatched_units"] for s in shipments], [40, 30, 0])
        self.assertEqual(dc.level, 100)
        self.assertEqual(manager.in_transit_units, 0)

    def test_normal_and_emergency_share_the_same_reservations(self):
        env, fg, dc, manager = self.network(finished=120, dc_stock=0, threshold=60)
        env.process(manager.emergency_dispatch(60))
        env.run(until=0.25)
        self.assertEqual(manager.in_transit_units, 100)
        self.assertEqual(fg.level, 20)
        env.run(until=1.25)
        self.assertEqual(dc.level, 100)
        self.assertEqual(len(dc.put_queue), 0)

    def test_expedited_delivery_releases_its_reservation_after_half_a_day(self):
        env, _, dc, manager = self.network(finished=9)
        shipment = env.process(manager.emergency_dispatch(20, expedited=True))
        env.run(until=0.49)
        self.assertEqual(dc.level, 1)
        env.run(until=0.51)
        self.assertEqual(dc.level, 10)
        self.assertEqual(manager.in_transit_units, 0)
        self.assertEqual(shipment.value["dispatched_units"], 9)
        self.assertEqual(simulation_log[-1]["Time"], 0.5)

    def test_invalid_requests_are_logged_without_inventory_changes(self):
        for quantity in (0, -1, 1.5, True, "20", float("nan"), float("inf")):
            with self.subTest(quantity=quantity):
                env, fg, dc, manager = self.network()
                shipment = env.process(manager.emergency_dispatch(quantity))
                env.run(until=0.1)
                self.assertEqual(shipment.value["status"], "rejected")
                self.assertEqual((fg.level, dc.level, manager.in_transit_units), (100, 1, 0))
                self.assertEqual(len(fg.get_queue), 0)

    def test_empty_factory_full_dc_and_invalid_expedited_flag_are_rejected(self):
        for finished, stock, expedited in ((0, 1, False), (100, 100, False), (100, 1, "false")):
            with self.subTest(finished=finished, stock=stock, expedited=expedited):
                env, fg, dc, manager = self.network(finished=finished, dc_stock=stock)
                shipment = env.process(manager.emergency_dispatch(10, expedited))
                env.run(until=0.1)
                self.assertEqual(shipment.value["status"], "rejected")
                self.assertEqual((fg.level, dc.level), (finished, stock))

    def test_invalid_reorder_point_does_not_replace_the_previous_value(self):
        _, _, _, manager = self.network(threshold=20)
        for threshold in (-1, 101, 2.5, float("nan")):
            with self.assertRaises(ValueError):
                manager.s = threshold
            self.assertEqual(manager.s, 20)


if __name__ == "__main__":
    unittest.main()
