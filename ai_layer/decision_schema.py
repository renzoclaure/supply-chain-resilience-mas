# ai_layer/decision_schema.py

"""Strict structured decision output, separate from tools and physical execution.

Closed argument shapes are required by strict JSON-schema mode. The
public decision still contains tool_name, arguments, and academic_justification.
This module initializes no model clients and reads no credentials.
"""

from typing import Literal, Union

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator


class ClosedArguments(BaseModel):
    """Reject undeclared keys rather than silently discarding them."""

    model_config = ConfigDict(extra="forbid")


class ShipmentArguments(ClosedArguments):
    qty: StrictInt = Field(description="Whole units of existing factory finished goods to send to the DC.")
    expedited: StrictBool = Field(description="Expedite this factory-to-DC shipment only.")


class SupplierArguments(ClosedArguments):
    new_rate: StrictInt = Field(description="Non-negative whole units per future delivery of the controllable supplier.")


class ReorderArguments(ClosedArguments):
    new_s: StrictInt = Field(description="DC reorder point in units, not raw-material safety stock.")


class MaintainArguments(ClosedArguments):
    """Explicit abstention requires an empty argument object."""


class FinalDecision(BaseModel):
    """A structured proposal; schema compliance is not physical or academic validity."""

    model_config = ConfigDict(extra="forbid")
    tool_name: Literal["dispatch_emergency_truck", "adjust_supplier_capacity",
                       "modify_safety_stock", "maintain_current_policy"]
    arguments: Union[ShipmentArguments, SupplierArguments, ReorderArguments, MaintainArguments]
    academic_justification: str = Field(description="Nonempty evidence, objections, trade-offs, and limitations.")

    @model_validator(mode="after")
    def validate_action_pair(self):
        # The provider constrains each shape; locally check the relationship
        # between fields as well. Never substitute an action after a mismatch.
        expected = {
            "dispatch_emergency_truck": ShipmentArguments,
            "adjust_supplier_capacity": SupplierArguments,
            "modify_safety_stock": ReorderArguments,
            "maintain_current_policy": MaintainArguments,
        }
        if not isinstance(self.arguments, expected[self.tool_name]):
            raise ValueError("Arguments do not match the selected tool.")
        if not self.academic_justification.strip():
            raise ValueError("A nonempty academic justification is required.")
        return self


def structured_decision_model(model):
    """Use response_format, not a synthetic function named FinalDecision/json.

    The configured model supports strict JSON-schema output. Real
    physical tool execution remains a separate, audited step after validation.
    """
    return model.with_structured_output(FinalDecision, method="json_schema", strict=True)
