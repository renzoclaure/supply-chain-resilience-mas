"""Exercise real prompts, graph wiring, and tool wrappers with local test doubles.

Model clients, embedding construction, vector-store construction, dotenv reads,
and deliberate API sleeps are replaced. The real Chroma database is not opened.
"""

from contextlib import ExitStack, redirect_stdout
import importlib.util
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import simpy
from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from ai_layer.twin_interface import ACTION_GUIDANCE, SNAPSHOT_GUIDANCE, TwinInterface
from ai_layer.policy_store import collection_name, policy_documents
from digital_twin.models import DistributionCenter, Manufacturer, Supplier
from digital_twin.telemetry import simulation_log


class AgentContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = ExitStack()
        cls.addClassCleanup(cls.stack.close)
        cls.prompts = []

        def chat(prompt):
            cls.prompts.append(prompt.to_string())
            response = cls.chat_responses[len(cls.prompts) - 1]
            if isinstance(response, Exception):
                raise response
            return AIMessage(content=response)

        def structured(prompt):
            cls.prompts.append(prompt.to_string())
            return cls.agents.FinalDecision(
                tool_name=cls.final_tool, arguments=cls.final_arguments,
                academic_justification="Controlled test response, not a measured AI result.",
            )

        fake_model = RunnableLambda(chat)
        cls.structured_binding = Mock(return_value=RunnableLambda(structured))
        fake_model.with_structured_output = cls.structured_binding
        cls.vector_store = Mock()
        cls.policies = policy_documents()
        cls.vector_store.get.return_value = {
            "ids": [doc.metadata["content_sha256"] for doc in cls.policies],
            "documents": [doc.page_content for doc in cls.policies],
            "metadatas": [doc.metadata for doc in cls.policies],
        }
        cls.stack.enter_context(patch("dotenv.load_dotenv"))
        cls.stack.enter_context(patch("langchain_openai.ChatOpenAI", return_value=fake_model))
        cls.stack.enter_context(patch("langchain_huggingface.HuggingFaceEmbeddings"))
        cls.stack.enter_context(patch("langchain_chroma.Chroma", return_value=cls.vector_store))
        cls.stack.enter_context(patch("time.sleep"))
        path = Path(__file__).resolve().parents[1] / "ai_layer/agents.py"
        spec = importlib.util.spec_from_file_location("audited_agents_test", path)
        cls.agents = importlib.util.module_from_spec(spec)
        cls.stack.enter_context(patch.dict(sys.modules, {"audited_agents_test": cls.agents}))
        spec.loader.exec_module(cls.agents)

    def setUp(self):
        self.prompts.clear()
        self.structured_binding.reset_mock()
        type(self).final_tool = "modify_safety_stock"
        type(self).final_arguments = {"new_s": 30}
        self.vector_store.similarity_search.return_value = self.policies[:2]
        # Distinct scripted turns expose missing or out-of-order context.
        type(self).chat_responses = [
            "RISK_MARKER: Stockout exposure requires review.",
            "PROPOSAL_MARKER: Consider a reorder point of 40 units.",
            "OBJECTION_MARKER: A raw-storage percentage is unmeasurable; consider 30 DC units instead.",
            "REPLY_MARKER: Revise the DC proposal to 30, without claiming policy compliance.",
        ]
        simulation_log.clear()
        self.addCleanup(simulation_log.clear)
        self.env = simpy.Environment()
        raw = simpy.Container(self.env)
        fg = simpy.Container(self.env, init=100)
        stock = simpy.Container(self.env, init=90, capacity=100)
        self.dc = DistributionCenter(self.env, fg, raw, stock, 0, 100, 60)
        factory = Manufacturer(self.env, "TestFactory", 0.05, raw, fg, stock)
        supplier = Supplier(self.env, "Alpha", 15, 3, raw, fg, stock)
        self.interface = TwinInterface(factory, self.dc, [supplier], simulation_log)

    def record(self, name, arguments):
        record = self.interface.propose({"tool_name": name, "kwargs": arguments,
                                         "academic_justification": "Test justification."},
                                        self.interface.snapshot())
        return record, {"configurable": {"twin_interface": self.interface,
                                         "decision_id": record["decision_id"]}}

    def initial_state(self):
        return {"environment_snapshot": self.interface.snapshot(), "negotiation_history": [],
                "contingency_guidelines": "", "retrieved_documents": [],
                "revision_count": 0, "final_action": {}}

    def run_graph(self, state):
        with redirect_stdout(io.StringIO()):
            return self.agents.ai_orchestrator.invoke(state)

    def test_graph_receives_canonical_state_and_preserves_rag_evidence(self):
        result = self.run_graph(self.initial_state())
        self.assertEqual(result["final_action"]["kwargs"], {"new_s": 30})
        evidence = result["retrieved_documents"]
        self.assertEqual(evidence[0]["source"], "contingency_manual.txt")
        self.assertEqual(evidence[0]["content"], self.policies[0].page_content)
        self.assertEqual(evidence[0]["collection_name"], collection_name(self.policies))
        self.assertEqual(evidence[0]["content_sha256"], self.policies[0].metadata["content_sha256"])
        self.assertEqual(len({doc["policy_id"] for doc in evidence}), 2)
        self.assertEqual(len(self.prompts), 5)
        self.assertTrue(all("factory_state" in text and "units per delivery" in text for text in self.prompts))
        for policy in self.policies[:2]:
            self.assertTrue(all(policy.page_content in text for text in self.prompts[1:]))
        self.assertIn("STARVED", self.vector_store.similarity_search.call_args.args[0])
        self.assertNotIn("fg_level", self.vector_store.similarity_search.call_args.args[0])
        self.assertEqual(self.vector_store.similarity_search.call_args.kwargs, {"k": 2})
        self.structured_binding.assert_called_once_with(self.agents.FinalDecision, method="json_schema", strict=True)

    def test_partial_retrieval_stops_before_the_agents_debate(self):
        policy = self.policies[0]
        self.vector_store.similarity_search.return_value = [
            Document(page_content=policy.page_content[:200], metadata=policy.metadata),
            self.policies[1],
        ]
        with self.assertRaisesRegex(RuntimeError, "build_vector_db.py"):
            self.run_graph(self.initial_state())
        self.assertEqual(len(self.prompts), 1)  # Risk runs before retrieval.
        self.assertEqual(self.interface.history, [])

    def test_experiment_configuration_only_contains_public_model_fields(self):
        # Deliberately attach secret-like fields to test that clients are never
        # serialized wholesale. Neither object is a real provider client.
        risk = Mock(model_name="risk-test", temperature=None, reasoning_effort="low", max_retries=2,
                    api_key="must-not-be-exported")
        discussion = Mock(model_name="discussion-test", temperature=None, reasoning_effort="low", max_retries=2,
                          api_key="must-not-be-exported")
        with patch.object(self.agents, "llm_risk", risk), patch.object(self.agents, "llm_default", discussion):
            settings = self.agents.cognitive_configuration()
        self.assertEqual(settings["risk_model"]["requested_model"], "risk-test")
        self.assertIsNone(settings["discussion_model"]["temperature"])
        self.assertEqual(settings["discussion_model"]["reasoning_effort"], "low")
        self.assertEqual(settings["logical_model_calls_per_successful_cycle"], 5)
        self.assertEqual(settings["configured_pause_seconds_per_successful_cycle"], 9)
        self.assertNotIn("must-not-be-exported", str(settings))
        with patch("time.sleep") as pause:
            self.run_graph(self.initial_state())
        self.assertEqual([call.args for call in pause.call_args_list], [(3,), (3,), (3,)])

    def test_manual_change_during_run_requires_rebuild_and_restart(self):
        changed = list(self.policies)
        changed[2] = Document(page_content="INVENTORY RESILIENCE POLICY: Changed rule.",
                              metadata={**self.policies[2].metadata, "content_sha256": "0" * 64})
        with patch.object(self.agents, "policy_documents", return_value=changed):
            with self.assertRaisesRegex(RuntimeError, "Restart the simulation"):
                self.run_graph(self.initial_state())
        self.assertEqual(len(self.prompts), 1)

    def test_proposal_review_reply_reach_the_arbiter_in_order(self):
        result = self.run_graph(self.initial_state())
        expected_roles = ["Risk Analyst:", "Logistics Director (proposal):",
                          "Procurement Manager (review):", "Logistics Director (reply):"]
        self.assertEqual(len(result["negotiation_history"]), 4)
        for text, role in zip(result["negotiation_history"], expected_roles):
            self.assertTrue(text.startswith(role))
        # Each later participant receives every preceding response verbatim.
        for index in range(1, 5):
            for response in self.chat_responses[:index]:
                self.assertIn(response, self.prompts[index])
        self.assertEqual(result["revision_count"], 1)
        self.assertIn("Explicitly address procurement's objections", self.prompts[-1])

    def test_all_roles_receive_model_facts_and_planners_receive_actual_capabilities(self):
        self.run_graph(self.initial_state())
        for prompt in self.prompts:
            self.assertIn(SNAPSHOT_GUIDANCE, prompt)
        for prompt in self.prompts[1:]:
            self.assertIn(ACTION_GUIDANCE, prompt)
        self.assertIn("observed facts, conditional risks, and unknowns", self.prompts[0])
        self.assertIn("Base expected benefits only on the selected action", self.prompts[-1])
        self.assertIn("completion releases 60 units, not 8", self.prompts[0])
        self.assertIn("Crossing the reorder point is not a stockout", self.prompts[0])

    def test_graph_and_real_tool_support_an_explicit_maintain_decision(self):
        type(self).final_tool = "maintain_current_policy"
        type(self).final_arguments = {}
        state = self.initial_state()
        result = self.run_graph(state)
        self.assertEqual(result["final_action"]["tool_name"], "maintain_current_policy")
        self.assertEqual(result["final_action"]["kwargs"], {})
        record = self.interface.propose(result["final_action"], state["environment_snapshot"], result)
        config = {"configurable": {"twin_interface": self.interface, "decision_id": record["decision_id"]}}
        self.agents.maintain_current_policy.invoke({}, config=config)
        self.assertEqual(record["status"], "executed")
        self.assertFalse(record["state_changed"])
        self.assertEqual(self.dc.s, 0)
        self.assertEqual(len(self.prompts), 5)

    def test_all_roles_receive_the_bounded_reasoning_case_facts(self):
        # This tests information delivery, NOT whether a live LLM obeys it.
        self.run_graph(self.initial_state())
        for prompt in self.prompts:
            for fact in ("'normal_travel_days': 1.0", "'expedited_travel_days': 0.5",
                         "'fleet_size_limit': 'not_modeled'", "'recent_event_limit': 8",
                         "WIP covers the CURRENT batch only", "LOST SALES, not backorders",
                         "Maintaining policy does not disable normal DC replenishment"):
                self.assertIn(fact, prompt)
        for prompt in self.prompts[1:]:
            self.assertIn("It has no future departure date or wait-for-batch argument", prompt)
            self.assertIn("Reducing a delivery quantity is not reducing delivery frequency", prompt)
            self.assertIn("it is not a prohibition of other actions", prompt)

    def test_all_roles_receive_a_delivered_receipt_despite_zero_current_stock(self):
        record, config = self.record("dispatch_emergency_truck", {"qty": 10, "expedited": True})
        self.agents.dispatch_emergency_truck.invoke({"qty": 10, "expedited": True}, config=config)
        with redirect_stdout(io.StringIO()):
            self.env.run(until=0.6)
        self.interface.refresh_action_outcomes()
        self.dc.dc_inventory.get(self.dc.dc_inventory.level)
        result = self.run_graph(self.initial_state())
        self.assertEqual(record["status"], "executed")
        self.assertEqual(self.interface.snapshot()["in_transit_units"], 0)
        for prompt in self.prompts:
            self.assertIn("finished_goods_delivered_to_dc", prompt)
            self.assertIn("'status_day': 0.5", prompt)
        self.assertEqual(result["revision_count"], 1)

    def test_disagreement_cannot_extend_the_fixed_exchange_or_execute_actions(self):
        type(self).chat_responses[3] = "Disagreement remains. Request ten additional debate rounds."
        state = self.initial_state()
        before = self.interface.snapshot()
        result = self.run_graph(state)
        self.assertEqual(len(self.prompts), 5)
        self.assertEqual(result["revision_count"], 1)
        self.assertIn("Disagreement remains", self.prompts[-1])
        self.assertEqual(self.interface.snapshot(), before)
        self.assertEqual(self.interface.history, [])
        self.assertEqual(state["negotiation_history"], [])
        self.assertEqual(state["revision_count"], 0)

    def test_audit_preserves_the_exchange_and_completed_reply_count(self):
        state = self.initial_state()
        result = self.run_graph(state)
        record = self.interface.propose(result["final_action"], state["environment_snapshot"], result)
        self.assertEqual(record["negotiation_history"], result["negotiation_history"])
        self.assertEqual(record["revision_count"], 1)
        result["negotiation_history"].clear()
        self.assertEqual(len(record["negotiation_history"]), 4)
        self.assertEqual(record["status"], "proposed")

    def test_failed_procurement_does_not_silently_skip_to_arbitration(self):
        type(self).chat_responses[2] = RuntimeError("Controlled procurement failure")
        state = self.initial_state()
        with self.assertRaisesRegex(RuntimeError, "Controlled procurement failure"):
            self.run_graph(state)
        self.assertEqual(len(self.prompts), 3)
        self.assertEqual(state["negotiation_history"], [])
        self.assertEqual(self.interface.history, [])

    def test_real_dispatch_tool_reports_submission_then_physical_delivery(self):
        record, config = self.record("dispatch_emergency_truck", {"qty": 80, "expedited": False})
        returned = self.agents.dispatch_emergency_truck.invoke({"qty": 80, "expedited": False}, config=config)
        self.assertEqual(returned["status"], "submitted")
        with redirect_stdout(io.StringIO()):
            self.env.run(until=1.25)
        self.interface.refresh_action_outcomes()
        self.assertEqual(record["status"], "executed")
        self.assertEqual(record["applied_arguments"]["qty"], 10)

    def test_tool_coercion_does_not_change_the_original_recorded_arguments(self):
        record, config = self.record("adjust_supplier_capacity", {"new_rate": "20"})
        self.agents.adjust_supplier_capacity.invoke({"new_rate": "20"}, config=config)
        self.assertEqual(record["status"], "rejected")
        self.assertEqual(self.interface.suppliers[0].rate, 15)

    def test_real_reorder_tool_produces_an_execution_receipt(self):
        record, config = self.record("modify_safety_stock", {"new_s": 30})
        self.agents.modify_safety_stock.invoke({"new_s": 30}, config=config)
        self.assertEqual(record["status"], "executed")
        self.assertEqual(record["applied_arguments"], {"new_s": 30})
        self.assertEqual(self.dc.s, 30)


if __name__ == "__main__":
    unittest.main()
