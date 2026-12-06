"""Exercise the real OpenAI adapter with a mocked SDK transport, never a live API."""

import json
import unittest
from unittest.mock import Mock

import httpx
from openai import BadRequestError
from openai.types.chat.parsed_chat_completion import (
    ParsedChatCompletion,
    ParsedChatCompletionMessage,
    ParsedChoice,
)
from langchain_openai import ChatOpenAI
from pydantic import ValidationError

from ai_layer.decision_schema import FinalDecision, structured_decision_model


class DecisionSchemaTests(unittest.TestCase):
    def setUp(self):
        # Supplying resource clients prevents SDK construction and network access.
        self.root_client = Mock()
        self.model = ChatOpenAI(model="gpt-5-mini", api_key="offline-test-only",
                                reasoning_effort="low", client=Mock(),
                                async_client=Mock(), max_retries=0)
        # The strict-schema path uses the SDK root client rather than the resource client.
        self.model.root_client = self.root_client
        self.parse_request = self.root_client.chat.completions.with_raw_response.parse

    def reply(self, payload, *, parsed=True):
        """Configure a controlled OpenAI SDK response without calling the API."""
        parsed_value = FinalDecision.model_validate(payload) if parsed else None
        completion = ParsedChatCompletion(
            id="offline-test",
            choices=[ParsedChoice(
                finish_reason="stop",
                index=0,
                message=ParsedChatCompletionMessage(
                    role="assistant",
                    content=json.dumps(payload),
                    parsed=parsed_value,
                ),
            )],
            created=0,
            model="gpt-5-mini",
            object="chat.completion",
        )
        raw_response = Mock(headers={})
        raw_response.parse.return_value = completion
        self.parse_request.return_value = raw_response

    def decision(self, tool="maintain_current_policy", arguments=None):
        return {"tool_name": tool, "arguments": {} if arguments is None else arguments,
                "academic_justification": "Controlled response for format testing only."}

    def test_all_four_actions_round_trip_through_real_adapter(self):
        for tool, arguments in (
            ("maintain_current_policy", {}),
            ("dispatch_emergency_truck", {"qty": 16, "expedited": False}),
            ("adjust_supplier_capacity", {"new_rate": 12}),
            ("modify_safety_stock", {"new_s": 60}),
        ):
            with self.subTest(tool=tool):
                payload = self.decision(tool, arguments)
                self.reply(payload)
                result = structured_decision_model(self.model).invoke("Return one decision JSON object.")
                self.assertEqual(result.model_dump(), payload)

    def test_wire_request_uses_strict_json_schema_and_no_function_tools(self):
        self.reply(self.decision())
        structured_decision_model(self.model).invoke("Return one decision JSON object.")
        request = self.parse_request.call_args.kwargs
        self.assertNotIn("tools", request)
        self.assertNotIn("tool_choice", request)
        self.assertIs(request["response_format"], FinalDecision)
        self.assertEqual(request["model"], "gpt-5-mini")
        self.assertEqual(request["reasoning_effort"], "low")
        self.assertNotIn("temperature", request)
        schema = FinalDecision.model_json_schema()

        def check_closed_objects(value):
            if isinstance(value, dict):
                if value.get("type") == "object":
                    self.assertIs(value.get("additionalProperties"), False)
                    self.assertEqual(set(value.get("required", [])), set(value.get("properties", {})))
                for child in value.values():
                    check_closed_objects(child)
            elif isinstance(value, list):
                for child in value:
                    check_closed_objects(child)

        check_closed_objects(schema)

    def test_wrong_pair_extra_fields_missing_reason_and_coercible_types_are_rejected(self):
        cases = [
            self.decision("maintain_current_policy", {"new_s": 60}),
            self.decision("dispatch_emergency_truck", {"qty": "16", "expedited": False}),
            self.decision("dispatch_emergency_truck", {"qty": True, "expedited": False}),
            self.decision("dispatch_emergency_truck", {"qty": 16, "expedited": "false"}),
            self.decision("maintain_current_policy", {"extra": 1}),
            {**self.decision(), "academic_justification": " "},
            {"tool_name": "maintain_current_policy", "arguments": {}},
            {**self.decision(), "extra": 1},
        ]
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(ValidationError):
                FinalDecision.model_validate(payload)

    def test_json_function_envelope_is_not_salvaged_as_a_decision(self):
        self.reply({"name": "json", "arguments": self.decision()}, parsed=False)
        with self.assertRaises(ValueError):
            structured_decision_model(self.model).invoke("Return one decision JSON object.")

    def test_incomplete_json_response_does_not_create_a_default_action(self):
        self.reply({"tool_name": "maintain_current_policy", "arguments": {}}, parsed=False)
        with self.assertRaises(ValueError):
            structured_decision_model(self.model).invoke("Return one decision JSON object.")

    def test_provider_error_propagates_without_creating_a_decision(self):
        response = httpx.Response(400, request=httpx.Request("POST", "https://example.invalid/offline-test"))
        self.parse_request.side_effect = BadRequestError(
            "Controlled failure", response=response,
            body={"error": {"code": "invalid_request_error"}},
        )
        with self.assertRaises(BadRequestError):
            structured_decision_model(self.model).invoke("Return one decision JSON object.")
        self.parse_request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
