"""Controlled observations and decision receipts using the actual physical twin."""

import io
import json
import unittest
from unittest.mock import patch

import simpy

from ai_layer.twin_interface import TwinInterface, execute_audited_tool
from digital_twin.models import Manufacturer, DistributionCenter, Supplier
from digital_twin.telemetry import simulation_log


class TwinInterfaceTests(unittest.TestCase):
    def setUp(self):
        simulation_log.clear()
        self.addCleanup(simulation_log.clear)
        quiet = patch("sys.stdout", new_callable=io.StringIO)
        quiet.start()
        self.addCleanup(quiet.stop)

    def network(self, raw_units=0, finished_units=100, dc_units=90, initial_time=0):
        env = simpy.Environment(initial_time=initial_time)
        raw = simpy.Container(env, init=raw_units)
        fg = simpy.Container(env, init=finished_units)
        stock = simpy.Container(env, init=dc_units, capacity=100)
        dc = DistributionCenter(env, fg, raw, stock, 0, 100, 60)
        factory = Manufacturer(env, "TestFactory", 0.05, raw, fg, stock)
        suppliers = [Supplier(env, "Alpha", 15, 3, raw, fg, stock),
                     Supplier(env, "Beta", 30, 7, raw, fg, stock)]
        return env, TwinInterface(factory, dc, suppliers, simulation_log)

    def proposal(self, interface, tool="dispatch_emergency_truck", arguments=None):
        decision = {"tool_name": tool, "kwargs": {"qty": 80, "expedited": False} if arguments is None else arguments,
                    "academic_justification": "Controlled test of a physically constrained action."}
        return interface.propose(decision, interface.snapshot())

    def test_snapshot_distinguishes_wip_starvation_and_breakdown(self):
        env, interface = self.network(raw_units=40, finished_units=0)
        env.run(until=0.5)
        producing = interface.snapshot()
        self.assertEqual(producing["factory_state"], "PRODUCING")
        self.assertEqual(producing["available_raw_material"], 0)
        self.assertEqual(producing["factory_finished_goods"], 0)
        self.assertEqual(producing["wip_units"], 40)
        interface.factory.start_breakdown()
        env.run(until=0.6)
        broken = interface.snapshot()
        self.assertEqual(broken["factory_state"], "DOWN")
        self.assertTrue(broken["factory_broken"])
        self.assertEqual(broken["remaining_processing_days"], 1.5)
        self.assertNotIn("repair_day", broken)
        self.assertIsNone(broken["raw_material_capacity_units"])
        json.dumps(broken, allow_nan=False)

    def test_reduced_shipment_preserves_proposal_and_records_actual_arrival(self):
        env, interface = self.network()
        record = self.proposal(interface)
        interface.execute(record["decision_id"])
        self.assertEqual(record["status"], "submitted")
        self.assertIsNone(record["state_changed"])
        env.run(until=0.25)
        interface.refresh_action_outcomes()
        self.assertEqual(record["status"], "in_transit")
        self.assertTrue(record["state_changed"])
        self.assertEqual(record["validation_status"], "reduced")
        self.assertEqual(record["arguments"]["qty"], 80)
        self.assertEqual(record["applied_arguments"]["qty"], 10)
        self.assertEqual(record["limiting_constraints"], ["dc_unreserved_space"])
        env.run(until=1.25)
        interface.refresh_action_outcomes()
        self.assertEqual(record["status"], "executed")
        self.assertEqual(record["lifecycle"][-1]["day"], 1)
        self.assertIn("dc_unreserved_space", record["reason"])
        self.assertEqual(interface.snapshot()["recent_action_outcomes"][-1]["status"], "executed")

    def test_horizon_during_transit_does_not_claim_delivery(self):
        env, interface = self.network()
        record = self.proposal(interface)
        interface.execute(record["decision_id"])
        env.run(until=0.75)
        interface.refresh_action_outcomes()
        self.assertEqual(record["status"], "in_transit")
        self.assertNotIn("executed", [event["status"] for event in record["lifecycle"]])

    def test_execution_uses_current_stock_after_decision_delay(self):
        env, interface = self.network(dc_units=10)
        record = self.proposal(interface)
        interface.factory.fg_inv.get(95)
        env.run(until=0.5)
        interface.execute(record["decision_id"])
        env.run(until=0.75)
        interface.refresh_action_outcomes()
        self.assertEqual(record["observation"]["factory_finished_goods"], 100)
        self.assertEqual(record["execution_observation"]["factory_finished_goods"], 5)
        self.assertEqual(record["applied_arguments"]["qty"], 5)

    def test_empty_factory_and_full_dc_rejections_do_not_corrupt_stock(self):
        for fg, dc in ((0, 90), (100, 100)):
            with self.subTest(fg=fg, dc=dc):
                env, interface = self.network(finished_units=fg, dc_units=dc)
                record = self.proposal(interface)
                interface.execute(record["decision_id"])
                env.run(until=0.1)
                interface.refresh_action_outcomes()
                self.assertEqual(record["status"], "rejected")
                self.assertEqual(interface.factory.fg_inv.level, fg)
                self.assertEqual(interface.dc.dc_inventory.level, dc)

    def test_invalid_settings_are_rejected_without_fallback_or_state_change(self):
        _, interface = self.network()
        for tool, args in (("modify_safety_stock", {"new_s": 101}),
                           ("adjust_supplier_capacity", {"new_rate": -1}),
                           ("adjust_supplier_capacity", {"new_rate": "10"}),
                           ("adjust_supplier_capacity", {"new_rate": float("nan")})):
            record = self.proposal(interface, tool, args)
            interface.execute(record["decision_id"])
            self.assertEqual(record["status"], "rejected")
        self.assertEqual(interface.suppliers[0].rate, 15)
        self.assertEqual(interface.dc.s, 0)
        json.dumps(interface.history, allow_nan=False)

    def test_valid_setting_change_is_executed_once_and_names_the_controllable_supplier(self):
        _, interface = self.network()
        record = self.proposal(interface, "adjust_supplier_capacity", {"new_rate": 20})
        config = {"configurable": {"twin_interface": interface, "decision_id": record["decision_id"]}}
        execute_audited_tool("adjust_supplier_capacity", config)
        lifecycle = list(record["lifecycle"])
        execute_audited_tool("adjust_supplier_capacity", config)
        self.assertEqual(record["lifecycle"], lifecycle)
        self.assertEqual(record["status"], "executed")
        self.assertEqual(record["previous_arguments"], {"new_rate": 15})
        self.assertEqual(interface.suppliers[0].rate, 20)
        self.assertEqual(interface.suppliers[1].rate, 30)
        self.assertEqual(interface.snapshot()["controllable_supplier"], "Alpha")

    def test_duplicate_shipment_execution_and_refresh_do_not_duplicate_effects(self):
        env, interface = self.network()
        record = self.proposal(interface)
        interface.execute(record["decision_id"])
        interface.execute(record["decision_id"])
        env.run(until=0.25)
        interface.refresh_action_outcomes()
        lifecycle = list(record["lifecycle"])
        interface.refresh_action_outcomes()
        self.assertEqual(record["lifecycle"], lifecycle)
        self.assertEqual(interface.dc.in_transit_units, 10)

    def test_concurrent_shipments_are_correlated_to_their_own_decisions(self):
        env, interface = self.network(finished_units=200, dc_units=10)
        first, second = self.proposal(interface), self.proposal(interface)
        interface.execute(first["decision_id"])
        interface.execute(second["decision_id"])
        env.run(until=1.25)
        interface.refresh_action_outcomes()
        self.assertEqual(first["applied_arguments"]["qty"], 60)
        self.assertEqual(second["applied_arguments"]["qty"], 30)
        self.assertNotEqual(first["shipment_id"], second["shipment_id"])
        self.assertEqual(first["status"], "executed")
        self.assertEqual(second["status"], "executed")

    def test_unknown_tool_extra_arguments_and_missing_justification_are_rejected(self):
        _, interface = self.network()
        invalid = [self.proposal(interface, "unknown", {}),
                   self.proposal(interface, "modify_safety_stock", {"new_s": 10, "extra": 1}),
                   self.proposal(interface, "modify_safety_stock", {"new_s": 10})]
        invalid[-1]["academic_justification"] = ""
        for record in invalid:
            interface.execute(record["decision_id"])
            self.assertEqual(record["status"], "rejected")
        self.assertEqual(interface.dc.s, 0)

    def test_proposal_keeps_an_independent_copy_of_observation_and_rag_evidence(self):
        _, interface = self.network()
        observation = interface.snapshot()
        context = {"retrieved_documents": [{"content": "Test policy text", "source": "fixture"}]}
        record = interface.propose({}, observation, context)
        observation["factory_finished_goods"] = 999
        context["retrieved_documents"][0]["content"] = "Changed"
        self.assertEqual(record["observation"]["factory_finished_goods"], 100)
        self.assertEqual(record["retrieved_documents"][0]["content"], "Test policy text")

    def test_delivered_shipment_remains_delivered_after_stock_is_consumed(self):
        # Reproduce the reported day-17 arrival / day-25 empty-DC distinction.
        env, interface = self.network(finished_units=16, dc_units=69, initial_time=16.5)
        for supplier in interface.suppliers:
            supplier.rate = 0  # Isolate this shipment from later replenishment.
        record = self.proposal(interface, arguments={"qty": 16, "expedited": True})
        interface.execute(record["decision_id"])
        env.run(until=17.1)
        interface.refresh_action_outcomes()
        interface.dc.dc_inventory.get(interface.dc.dc_inventory.level)
        env.run(until=25)
        interface.refresh_action_outcomes()
        observation = interface.snapshot()
        receipt = observation["recent_action_outcomes"][0]
        self.assertEqual(observation["dc_finished_goods"], 0)
        self.assertEqual(observation["in_transit_units"], 0)
        self.assertEqual(receipt["effect"], "finished_goods_delivered_to_dc")
        self.assertEqual(receipt["status_day"], 17)
        self.assertEqual(receipt["applied_arguments"]["qty"], 16)

    def test_pending_and_rejected_actions_do_not_claim_delivery(self):
        env, interface = self.network()
        record = self.proposal(interface)
        self.assertEqual(interface.snapshot()["recent_action_outcomes"][0]["effect"], "not_applied")
        interface.execute(record["decision_id"])
        self.assertEqual(interface.snapshot()["recent_action_outcomes"][0]["effect"], "scheduled_only")
        env.run(until=0.25)
        interface.refresh_action_outcomes()
        self.assertEqual(interface.snapshot()["recent_action_outcomes"][0]["effect"], "finished_goods_in_transit_to_dc")
        invalid = self.proposal(interface, "modify_safety_stock", {"new_s": 101})
        interface.execute(invalid["decision_id"])
        rejected = interface.snapshot()["recent_action_outcomes"][-1]
        self.assertEqual(rejected["effect"], "not_applied")
        self.assertEqual(rejected["status_day"], 0.25)

    def test_executed_setting_changes_are_not_inventory_receipts(self):
        _, interface = self.network()
        before = interface.snapshot()
        for tool, arguments, effect in (
            ("adjust_supplier_capacity", {"new_rate": 20}, "supplier_delivery_quantity_changed"),
            ("modify_safety_stock", {"new_s": 30}, "dc_reorder_point_changed"),
        ):
            record = self.proposal(interface, tool, arguments)
            interface.execute(record["decision_id"])
            observation = interface.snapshot()
            receipt = observation["recent_action_outcomes"][-1]
            self.assertEqual(receipt["effect"], effect)
            self.assertEqual(receipt["status_day"], 0)
            for field in ("available_raw_material", "factory_finished_goods", "dc_finished_goods"):
                self.assertEqual(observation[field], before[field])

    def test_observation_parameters_are_read_only_and_do_not_reveal_arrival_draws(self):
        _, interface = self.network()
        random_states = [supplier.rng.getstate() for supplier in interface.suppliers]
        observation = interface.snapshot()
        self.assertEqual(observation["schema_version"], "twin-observation-v4")
        self.assertEqual(observation["recent_event_window_days"], 2)
        self.assertEqual(observation["recent_event_limit"], 8)
        self.assertEqual(observation["unfulfilled_demand_handling"], "lost_sales_no_backlog")
        self.assertEqual(observation["transport_rules"], {
            "normal_travel_days": 1.0, "expedited_travel_days": 0.5,
            "travel_clock_starts_at": "departure", "capacity_scope": "per_shipment",
            "fleet_size_limit": "not_modeled", "normal_replenishment_continues_without_ai": True,
        })
        self.assertEqual(observation["dc_inventory_position_units"], 90)
        self.assertEqual(observation["suppliers"][0], {
            "name": "Alpha", "delivery_quantity_units": 15, "interval_mode_days": 3,
            "interval_min_days": 2, "interval_max_days": 5,
        })
        self.assertEqual(random_states, [supplier.rng.getstate() for supplier in interface.suppliers])
        self.assertEqual(interface.snapshot(), observation)
        self.assertNotIn("next_arrival_day", observation["suppliers"][0])

    def test_customer_stockout_scope_and_outcome_copies_are_explicit(self):
        _, interface = self.network()
        simulation_log.append({"Time": 0, "Event": "STOCKOUT", "Quantity": 7})
        record = self.proposal(interface, "modify_safety_stock", {"new_s": 30})
        interface.execute(record["decision_id"])
        observation = interface.snapshot()
        self.assertEqual(observation["recent_events"][0]["event_scope"], "dc_customer_demand")
        observation["recent_action_outcomes"][0]["applied_arguments"]["new_s"] = 99
        self.assertEqual(record["applied_arguments"]["new_s"], 30)

    def test_same_value_assignment_is_executed_without_claiming_a_change(self):
        _, interface = self.network()
        for tool, arguments, effect in (
            ("modify_safety_stock", {"new_s": 0}, "dc_reorder_point_unchanged"),
            ("adjust_supplier_capacity", {"new_rate": 15}, "supplier_delivery_quantity_unchanged"),
        ):
            record = self.proposal(interface, tool, arguments)
            interface.execute(record["decision_id"])
            self.assertEqual(record["status"], "executed")
            self.assertFalse(record["state_changed"])
            self.assertEqual(interface.snapshot()["recent_action_outcomes"][-1]["effect"], effect)

    def test_maintain_policy_changes_neither_settings_stocks_nor_random_streams(self):
        _, interface = self.network()
        before = interface.snapshot()
        random_states = [supplier.rng.getstate() for supplier in interface.suppliers]
        record = self.proposal(interface, "maintain_current_policy", {})
        interface.execute(record["decision_id"])
        self.assertEqual(record["status"], "executed")
        self.assertEqual(record["applied_arguments"], {})
        self.assertFalse(record["state_changed"])
        after = interface.snapshot()
        self.assertEqual(after["recent_action_outcomes"][-1]["effect"], "policy_maintained")
        for key in before.keys() - {"recent_action_outcomes"}:
            self.assertEqual(before[key], after[key])
        self.assertEqual(random_states, [supplier.rng.getstate() for supplier in interface.suppliers])
        lifecycle = list(record["lifecycle"])
        interface.execute(record["decision_id"])
        self.assertEqual(record["lifecycle"], lifecycle)

    def test_maintain_policy_requires_empty_arguments_and_nonempty_justification(self):
        _, interface = self.network()
        invalid = [self.proposal(interface, "maintain_current_policy", {"new_s": 30}),
                   self.proposal(interface, "maintain_current_policy", {})]
        invalid[1]["academic_justification"] = " "
        for record in invalid:
            interface.execute(record["decision_id"])
            self.assertEqual(record["status"], "rejected")
            self.assertFalse(record["state_changed"])

    def test_batch_completion_releases_sixty_units_not_remaining_time_divided_by_unit_time(self):
        env, interface = self.network(raw_units=60, finished_units=0)
        for supplier in interface.suppliers:
            supplier.rate = 0
        env.run(until=2.61)
        observation = interface.snapshot()
        self.assertAlmostEqual(observation["remaining_processing_days"], 0.39)
        self.assertEqual(observation["current_batch_output_units"], 60)
        self.assertEqual(observation["batch_release_mode"], "whole_batch_on_completion")
        self.assertEqual(observation["available_raw_material"], 0)
        env.run(until=3.01)
        self.assertEqual(interface.factory.fg_inv.level, 60)
        self.assertEqual(interface.snapshot()["current_batch_output_units"], 0)

    def test_crossing_reorder_point_leaves_inventory_available_for_customers(self):
        _, interface = self.network(dc_units=69)
        interface.dc.s = 60
        self.assertFalse(interface.snapshot()["dc_at_or_below_reorder_point"])
        interface.dc.dc_inventory.get(10)
        observation = interface.snapshot()
        self.assertEqual(observation["dc_finished_goods"], 59)
        self.assertTrue(observation["dc_at_or_below_reorder_point"])
        self.assertFalse(any(event["Event"] == "STOCKOUT" for event in simulation_log))

    def test_repair_before_execution_rejects_old_reduction_and_requires_fresh_decision(self):
        env, interface = self.network(raw_units=60, finished_units=0)
        env.run(until=0.1)
        interface.factory.start_breakdown()
        env.run(until=0.2)
        record = self.proposal(interface, "adjust_supplier_capacity", {"new_rate": 12})
        interface.factory.finish_repair()
        env.run(until=0.7)
        interface.execute(record["decision_id"])
        self.assertEqual(record["status"], "rejected")
        self.assertTrue(record["reassessment_required"])
        self.assertEqual(record["context_review"]["status"], "stale")
        self.assertEqual(record["context_review"]["changed_fields"]["factory_state"],
                         {"observed": "DOWN", "current": "PRODUCING"})
        self.assertEqual(interface.suppliers[0].rate, 15)
        self.assertIsNone(record["applied_arguments"])
        fresh = self.proposal(interface, "maintain_current_policy", {})
        interface.execute(fresh["decision_id"])
        self.assertEqual(fresh["context_review"]["status"], "matched")
        self.assertEqual(fresh["status"], "executed")

    def test_new_breakdown_invalidates_even_a_decision_to_maintain_policy(self):
        env, interface = self.network(raw_units=60)
        env.run(until=0.1)
        record = self.proposal(interface, "maintain_current_policy", {})
        interface.factory.start_breakdown()
        env.run(until=0.2)
        interface.execute(record["decision_id"])
        self.assertEqual(record["status"], "rejected")
        self.assertTrue(record["reassessment_required"])

    def test_missing_context_fails_without_applying_a_setting(self):
        _, interface = self.network()
        record = interface.propose({"tool_name": "modify_safety_stock", "kwargs": {"new_s": 30},
                                    "academic_justification": "Test."}, {})
        interface.execute(record["decision_id"])
        self.assertEqual(record["context_review"]["status"], "unavailable")
        self.assertEqual(record["status"], "rejected")
        self.assertEqual(interface.dc.s, 0)


if __name__ == "__main__":
    unittest.main()
