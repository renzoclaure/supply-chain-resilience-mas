"""Verify physical integration and reports without API calls or output writes."""

import contextlib
import io
import json
from pathlib import Path
import runpy
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, mock_open, patch

import pandas as pd

from digital_twin.models import Manufacturer
from ai_layer.twin_interface import execute_audited_tool
from digital_twin.telemetry import calculate_service_metrics, simulation_log
from run_audit import RunAudit


class MainDigitalTwinTests(unittest.TestCase):
    def test_baseline_needs_no_ai_and_matches_mas_when_every_decision_maintains_policy(self):
        fake_agents = types.ModuleType("ai_layer.agents")
        fake_agents.cognitive_configuration = lambda: {"provider": "offline_test_double"}
        fake_agents.ai_orchestrator = types.SimpleNamespace(invoke=Mock(return_value={
            "final_action": {"tool_name": "maintain_current_policy", "kwargs": {},
                             "academic_justification": "Controlled no-intervention policy."}}))
        for name in ("dispatch_emergency_truck", "adjust_supplier_capacity", "modify_safety_stock", "maintain_current_policy"):
            setattr(fake_agents, name, types.SimpleNamespace(
                invoke=lambda arguments, config, name=name: execute_audited_tool(name, config)))
        traces = {}
        self.addCleanup(simulation_log.clear)
        for treatment in ("baseline", "mas"):
            with patch.dict(sys.modules, {"ai_layer.agents": None if treatment == "baseline" else fake_agents}), \
                    patch.object(RunAudit, "_save", autospec=True) as save_summary, \
                    patch("os.makedirs"), patch.object(pd.DataFrame, "to_excel"), \
                    contextlib.redirect_stdout(io.StringIO()):
                namespace = runpy.run_path(str(Path(__file__).resolve().parents[1] / "main.py"))
                fake_open = mock_open()
                fake_open().write = lambda text: len(text)
                with patch.dict(namespace["main"].__globals__, {
                    "export_run_metadata": Mock(), "export_ai_alerts": Mock(),
                    "plot_inventory": Mock(), "open": fake_open,
                }):
                    namespace["main"](seed=42, treatment=treatment)
                traces[treatment] = list(simulation_log)
                audit = save_summary.call_args.args[0]
                self.assertEqual(audit.data["treatment"], treatment)
                if treatment == "baseline":
                    self.assertEqual(audit.data["cognitive_cycles"], [])
        self.assertEqual(traces["baseline"], traces["mas"])

    def test_real_main_records_a_cognitive_failure_without_completing_the_run(self):
        error = RuntimeError("Controlled model error; do not export its message")
        fake_agents = types.ModuleType("ai_layer.agents")
        fake_agents.cognitive_configuration = lambda: {"provider": "offline_test_double"}
        fake_agents.ai_orchestrator = types.SimpleNamespace(invoke=Mock(side_effect=error))
        for name in ("dispatch_emergency_truck", "adjust_supplier_capacity", "modify_safety_stock", "maintain_current_policy"):
            setattr(fake_agents, name, Mock())
        self.addCleanup(simulation_log.clear)
        test_root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(prefix=".tmp_failed_run_", dir=test_root) as root, \
                patch.dict(sys.modules, {"ai_layer.agents": fake_agents}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(Path(root).resolve().parent, test_root)
            namespace = runpy.run_path(str(Path(__file__).resolve().parents[1] / "main.py"))
            with self.assertRaises(RuntimeError) as raised:
                namespace["main"](seed=42, output_root=root)
            result_path = next(Path(root).glob("*/run_summary.json"))
            result = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertIs(raised.exception, error)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["simulated_until_day"], 16)
            self.assertEqual(result["cognitive_cycles"][0]["status"], "failed")
            self.assertIsNone(result["metrics"])
            self.assertFalse((result_path.parent / "inventory_plot.png").exists())
            fake_agents.dispatch_emergency_truck.invoke.assert_not_called()

    def test_real_main_records_initialization_failure_before_a_model_call(self):
        test_root = Path(__file__).resolve().parent
        with tempfile.TemporaryDirectory(prefix=".tmp_startup_failure_", dir=test_root) as root, \
                patch.dict(sys.modules, {"ai_layer.agents": None}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(Path(root).resolve().parent, test_root)
            namespace = runpy.run_path(str(Path(__file__).resolve().parents[1] / "main.py"))
            with self.assertRaises(ModuleNotFoundError):
                namespace["main"](seed=42, output_root=root)
            result_path = next(Path(root).glob("*/run_summary.json"))
            result = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["error"]["stage"], "startup")
            self.assertIsNone(result["simulated_until_day"])
            self.assertEqual(result["cognitive_cycles"], [])

    def test_real_main_preserves_material_and_reports_factory_time(self):
        self.verify_main("modify_safety_stock", {"new_s": 30})

    def test_real_main_runs_and_reassesses_explicit_maintain_decisions(self):
        self.verify_main("maintain_current_policy", {})

    def verify_main(self, selected_tool, selected_arguments):
        """Exercise both intervention and explicit abstention through the real entry point."""
        fake_agents = types.ModuleType("ai_layer.agents")
        fake_agents.cognitive_configuration = lambda: {"provider": "offline_test_double"}
        # A fixed test policy exercises receipts and next-cycle feedback. It is
        # not an evaluation of language-model decision quality.
        fake_agents.ai_orchestrator = types.SimpleNamespace(
            invoke=Mock(return_value={
                "final_action": {"tool_name": selected_tool, "kwargs": selected_arguments,
                                 "academic_justification": "Fixed integration-test policy."},
                "retrieved_documents": [{"content": "Test evidence", "source": "fixture"}],
            }),
        )
        for tool_name in ("dispatch_emergency_truck", "adjust_supplier_capacity", "modify_safety_stock", "maintain_current_policy"):
            setattr(fake_agents, tool_name, types.SimpleNamespace(
                invoke=lambda arguments, config, name=tool_name: execute_audited_tool(name, config),
            ))

        instances = []

        def create_factory(*args, **kwargs):
            factory = Manufacturer(*args, **kwargs)
            instances.append(factory)
            return factory

        self.addCleanup(simulation_log.clear)
        metadata_export = Mock()
        main_path = Path(__file__).resolve().parents[1] / "main.py"
        with patch.dict(sys.modules, {"ai_layer.agents": fake_agents}), \
                patch.object(RunAudit, "_save", autospec=True) as save_summary, \
                patch("os.makedirs") as create_directory, patch.object(pd.DataFrame, "to_excel") as export_excel, \
                contextlib.redirect_stdout(io.StringIO()) as output:
            namespace = runpy.run_path(str(main_path), run_name="digital_twin_test")
            main_globals = namespace["main"].__globals__
            fake_open = mock_open(read_data="[]")
            # Avoid retaining thousands of mocked JSON write calls for the audit log.
            fake_open().write = lambda text: len(text)
            with patch.dict(main_globals, {
                "Manufacturer": create_factory,
                "export_ai_alerts": Mock(),
                "export_run_metadata": metadata_export,
                "plot_inventory": Mock(),
                "open": fake_open,
            }):
                namespace["main"](seed=42)
                first_trace = list(simulation_log)
                namespace["main"](seed=42)
                self.assertEqual(first_trace, simulation_log)

        factory = instances[0]
        self.assertEqual(factory.env.now, 50)
        times = factory.get_time_metrics()
        self.assertAlmostEqual(times["breakdown_days"], 10)
        self.assertAlmostEqual(times["observed_days"], sum(times[key] for key in (
            "production_days", "starvation_days", "breakdown_days", "blocked_days",
        )))
        self.assertGreater(times["production_days"], 0)
        self.assertLess(times["utilization_pct"], 100)
        self.assertFalse(any(15 <= row["Time"] < 25 and row["Event"] == "End Production"
                             for row in simulation_log))

        service = calculate_service_metrics(simulation_log)
        audit = save_summary.call_args.args[0]
        self.assertEqual(audit.data["status"], "complete")
        self.assertEqual(audit.data["metrics"]["service"], service)
        self.assertEqual(audit.data["metrics"]["factory"], times)
        self.assertEqual(audit.data["cognitive_configuration"], {"provider": "offline_test_double"})
        self.assertGreater(service["demand_units"], 0)
        deliveries = sum(row["Quantity"] for row in simulation_log if row["Event"].startswith("Delivery Supplier"))
        departed = sum(row["Quantity"] for row in simulation_log if row["Event"].startswith("IN TRANSIT:"))
        arrived = sum(row["Quantity"] for row in simulation_log if row["Event"] == "DC: Truck arrives")
        initial_units = main_globals["RM_INIT"] + main_globals["FG_INIT"] + main_globals["SAFETY_STOCK"]
        final_units = factory.rm_inv.level + factory.fg_inv.level + factory.dc_inv.level + factory.wip_units
        self.assertEqual(initial_units + deliveries, final_units + departed - arrived + service["fulfilled_units"])

        self.assertEqual(simulation_log[-1]["Event"], "Simulation End")
        self.assertEqual(simulation_log[-1]["Time"], factory.env.now)
        self.assertEqual(simulation_log[-1]["WIP_Units"], factory.wip_units)
        self.assertIn("Productive Processing Time:", output.getvalue())
        self.assertIn("Breakdown Time: 10.00 days", output.getvalue())
        self.assertIn("Plant Utilization:", output.getvalue())
        self.assertEqual(export_excel.call_count, 2)
        folders = [call.args[0] for call in create_directory.call_args_list]
        self.assertEqual(len(set(folders)), 2)
        for index, call in enumerate(metadata_export.call_args_list):
            self.assertEqual(call.args[1], 42)
            self.assertEqual(call.args[0].parent, folders[index])
            self.assertEqual(export_excel.call_args_list[index].args[0].parent, folders[index])
        self.assertGreater(fake_agents.ai_orchestrator.invoke.call_count, 0)
        observations = [call.args[0]["environment_snapshot"] for call in fake_agents.ai_orchestrator.invoke.call_args_list]
        self.assertTrue(all(observation["schema_version"] == "twin-observation-v4" for observation in observations))
        self.assertTrue(any(observation["recent_action_outcomes"] and
                            observation["recent_action_outcomes"][-1]["status"] == "executed"
                            for observation in observations))
        last_config = fake_agents.ai_orchestrator.invoke.call_args.kwargs["config"]["configurable"]
        for record in last_config["twin_interface"].history:
            if record["reassessment_required"]:
                self.assertEqual(record["status"], "rejected")
                self.assertIsNone(record["applied_arguments"])
                self.assertEqual(record["context_review"]["status"], "stale")
            else:
                self.assertEqual(record["status"], "executed")
                self.assertEqual(record["applied_arguments"], selected_arguments)
            if selected_tool == "maintain_current_policy":
                self.assertFalse(record["state_changed"])
            self.assertEqual(record["retrieved_documents"][0]["content"], "Test evidence")
        # The real repair at day 25 must trigger reassessment on day 26,
        # without needing another STOCKOUT or replaying the old decision.
        history = last_config["twin_interface"].history
        cycles = audit.data["cognitive_cycles"]
        self.assertEqual([cycle["decision_id"] for cycle in cycles], [record["decision_id"] for record in history])
        self.assertTrue(all(cycle["status"] == "complete" for cycle in cycles))
        stale = next(record for record in history if record["day"] == 25)
        self.assertTrue(stale["reassessment_required"])
        review = next(record for record in history if record["day"] == 26)
        self.assertEqual(review["trigger"], "stale-decision reassessment")
        self.assertNotEqual(review["decision_id"], stale["decision_id"])
        self.assertEqual(review["reassessment_of"], stale["decision_id"])
        self.assertEqual(len({record["day"] for record in history}), len(history))
        self.assertTrue(all(record["day"] < 50 for record in history))
        self.assertTrue(all(record["day"] == int(record["day"]) for record in history))
        self.assertTrue(all(record["execution_observation"]["timestamp_day"] == record["day"] + 0.5
                            for record in history))
        # Every triggering event before the last observation is covered,
        # including events inside a preceding decision's half-day delay.
        alert_events = [row for row in simulation_log
                        if row["Time"] < 49 and ("STOCKOUT" in row["Event"] or "DISRUPTION" in row["Event"])]
        observation_days = {record["day"] for record in history}
        self.assertTrue(all(int(row["Time"]) + 1 in observation_days for row in alert_events))
        self.assertTrue(any(record["day"] <= row["Time"] < record["day"] + 0.5
                            for record in history for row in alert_events))


if __name__ == "__main__":
    unittest.main()
