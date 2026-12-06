# ai_layer/twin_interface.py

"""Observable state and action receipts between agents and the existing twin.

This module does not simulate production or shipping. It reads the physical
entities, delegates actions to them, and correlates their events with decisions.
"""

from copy import deepcopy
import math


SNAPSHOT_GUIDANCE = (
    "MODEL FACTS (use these to check claims in the discussion):\n"
    "Flow: suppliers -> factory raw material -> WIP -> factory finished goods "
    "-> truck -> DC finished goods -> customer. These are distinct stocks in units. "
    "Supplier deliveries do not enter the DC or use its truck/space limits. "
    "in_transit_units and dc_unreserved_space_units concern factory-to-DC finished goods only. "
    "dc_inventory_position_units includes DC stock plus reserved inbound goods; "
    "dc_reorder_point_units is a replenishment trigger, not raw-material safety stock.\n"
    "Crossing the reorder point is not a stockout: 69 minus 10 leaves 59 usable "
    "units even if the reorder point is 60. Any available units can serve demand; "
    "the DC need not reach its reorder point before selling.\n"
    "factory_state: DOWN means breakdown, STARVED means waiting for raw material, "
    "PRODUCING means processing WIP, and BLOCKED means waiting to store completed "
    "finished goods (possibly an instantaneous transition), not raw-material shortage. "
    "WIP already contains its raw material; completion creates finished goods, "
    "not their disappearance. current_batch_output_units is the WHOLE batch "
    "released on completion, not remaining_processing_days divided by unit time. "
    "For 60 WIP units with 0.39 days left, completion releases 60 units, not 8. "
    "WIP covers the CURRENT batch only; its completion does not replenish raw "
    "material for the NEXT batch. Zero raw stock now does not guarantee zero raw "
    "stock at completion: supplier deliveries may occur in between. "
    "This is conditional on completing processing and storage, not a guaranteed ETA. "
    "DOWN pauses work and does not consume the raw buffer. "
    "STOCKOUT events concern lost customer demand at the DC, not raw-material losses.\n"
    "Time is in days. remaining_processing_days is unfinished batch work, not a "
    "repair date or delivery ETA. The inverse of production_days_per_unit is "
    "processing capacity, not customer demand. Supplier delivery_quantity_units "
    "means units per delivery, not units per day. Supplier interval_*_days describe "
    "a triangular distribution between arrivals, not time remaining from now; "
    "interval_mode_days is neither a fixed interval nor its mean.\n"
    "transport_rules describe the existing factory-to-DC route: travel starts "
    "at DEPARTURE, after goods exist and execution is accepted. Non-expedited "
    "travel takes 1 day; expedited travel takes 0.5 day. Production completion "
    "is not DC arrival. truck_capacity_units is PER SHIPMENT, not a shared fleet "
    "limit; this model has no fleet-size or return-trip constraint. Concurrent "
    "shipments still share factory stock and reserved DC space. Maintaining "
    "policy does not disable normal DC replenishment.\n"
    "Customer stockouts are LOST SALES, not backorders: a later delivery may "
    "serve future demand but cannot recover previously lost sales. recent_events "
    "is a bounded window, not the complete history; absence there does not prove "
    "that starvation has never occurred.\n"
    "For recent_action_outcomes, read effect and status_day: an executed shipment "
    "was already delivered to the DC; it may since have been sold. Zero goods in "
    "transit does not mean it never arrived. An executed setting change is not a "
    "delivery. submitted is only scheduled; in_transit is departed, not delivered.\n"
    "Null storage capacity is unbounded in this model; a percentage-based policy "
    "cannot therefore be numerically verified. Check a retrieved policy's stated "
    "trigger before applying it. Observation may become stale during the action delay. "
    "Do not invent demand rates, depletion deadlines, prices, SLA results, supplier "
    "arrival dates, or repair dates. State missing information explicitly."
)


ACTION_GUIDANCE = (
    "AVAILABLE ACTIONS (one final tool only): "
    "maintain_current_policy() with empty arguments explicitly leaves all settings "
    "unchanged. Use it when no intervention is justified; do not call a setter "
    "with its existing value to pretend there was an intervention. "
    "dispatch_emergency_truck(qty, expedited) moves existing factory finished goods "
    "to the DC; expedited affects that route only. It has no future departure "
    "date or wait-for-batch argument. A possible future shipment is a conditional "
    "plan, not an executable scheduled action justified by current WIP alone. "
    "adjust_supplier_capacity(new_rate) sets non-negative whole units per delivery "
    "for controllable_supplier, effective at future delivery events; it does not "
    "change intervals, add a delivery, or create immediate raw stock. "
    "Reducing a delivery quantity is not reducing delivery frequency. While "
    "DOWN, a lower inflow does not drain existing raw stock. "
    "modify_safety_stock(new_s) sets the DC reorder point within DC capacity, "
    "not a raw-material threshold. No tool controls Beta, supplier expediting, "
    "factory repair, or delivery dates. Do not propose these as executable actions "
    "or include their assumed benefits in the justification. "
    "Check earlier agents' claims against the observation and these capabilities; "
    "agreement is not evidence. Distinguish observed facts from conditional "
    "estimates, and identify any policy the available tools cannot implement."
    " A policy whose trigger is absent creates no obligation under that rule; "
    "it is not a prohibition of other actions unless its wording says so. "
    "Keep an unmeasurable percentage limit unresolved rather than claiming "
    "either compliance or violation. "
    " Check arithmetic and units. Without quantified benefits and costs, do not "
    "claim the benefit outweighs the cost or that the decision is optimal."
)


def _action_outcome(record):
    """Translate an existing receipt into facts, never a prediction or new event."""
    summary = {key: deepcopy(record.get(key)) for key in (
        "decision_id", "tool_used", "status", "validation_status", "applied_arguments", "reason",
        "state_changed", "reassessment_required",
    )}
    lifecycle = record.get("lifecycle", [])
    summary["status_day"] = lifecycle[-1]["day"] if lifecycle else None
    completed_effects = {
        "dispatch_emergency_truck": "finished_goods_delivered_to_dc",
        "adjust_supplier_capacity": "supplier_delivery_quantity_changed",
        "modify_safety_stock": "dc_reorder_point_changed",
        "maintain_current_policy": "policy_maintained",
    }
    # Successfully assigning the existing value is not a parameter change.
    if record.get("state_changed") is False:
        completed_effects.update({
            "adjust_supplier_capacity": "supplier_delivery_quantity_unchanged",
            "modify_safety_stock": "dc_reorder_point_unchanged",
        })
    summary["effect"] = (
        completed_effects.get(record["tool_used"], "unknown")
        if record["status"] == "executed" else {
            "proposed": "not_applied", "submitted": "scheduled_only",
            "accepted": "accepted_only", "reduced": "accepted_with_reduced_quantity",
            "in_transit": "finished_goods_in_transit_to_dc", "rejected": "not_applied",
        }.get(record["status"], "unknown")
    )
    return summary


def _audit_value(value):
    """Keep malformed inputs readable without emitting non-standard JSON numbers."""
    if isinstance(value, dict):
        return {str(key): _audit_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_audit_value(item) for item in value]
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return repr(value)


class TwinInterface:
    """One run's observations and auditable decision lifecycle, without API calls."""

    def __init__(self, factory, dc, suppliers, event_log):
        self.factory, self.dc, self.suppliers = factory, dc, list(suppliers)
        self.env = factory.env
        self.event_log = event_log
        self.history = []
        self._records = {}
        self._event_cursor = 0

    def snapshot(self):
        """Read current information only; do not consume random draws or events."""
        factory, dc = self.factory, self.dc
        recent_events = [
            {"timestamp_day": row["Time"], "event": row["Event"], "quantity_units": row["Quantity"],
             "event_scope": "dc_customer_demand" if row["Event"] == "STOCKOUT" else "factory"}
            for row in self.event_log
            if self.env.now - 2 <= row["Time"] <= self.env.now
            and (row["Event"].startswith(("DISRUPTION", "RECOVERY", "Factory State:"))
                 or row["Event"] == "STOCKOUT")
        ][-8:]
        return {
            "schema_version": "twin-observation-v4",
            "timestamp_day": self.env.now,
            "available_raw_material": factory.rm_inv.level,
            "factory_finished_goods": factory.fg_inv.level,
            "dc_finished_goods": dc.dc_inventory.level,
            "factory_state": factory.state,
            "factory_broken": factory.is_broken,
            "wip_units": factory.wip_units,
            "current_batch_output_units": factory.wip_units,
            "batch_release_mode": "whole_batch_on_completion",
            "remaining_processing_days": factory.remaining_processing_days,
            "production_days_per_unit": factory.unit_time,
            "raw_material_capacity_units": factory.rm_inv.capacity if math.isfinite(factory.rm_inv.capacity) else None,
            "finished_goods_capacity_units": factory.fg_inv.capacity if math.isfinite(factory.fg_inv.capacity) else None,
            "dc_capacity_units": dc.S,
            "dc_reorder_point_units": dc.s,
            "truck_capacity_units": dc.truck_capacity,
            # Describe existing model rules, not future random events or a new
            # simulator. Behavioral regression tests keep these facts aligned
            # with DistributionCenter._dispatch and Customer.buy.
            "transport_rules": {
                "normal_travel_days": 1.0,
                "expedited_travel_days": 0.5,
                "travel_clock_starts_at": "departure",
                "capacity_scope": "per_shipment",
                "fleet_size_limit": "not_modeled",
                "normal_replenishment_continues_without_ai": True,
            },
            "unfulfilled_demand_handling": "lost_sales_no_backlog",
            "in_transit_units": dc.in_transit_units,
            "dc_inventory_position_units": dc.inventory_position,
            "dc_at_or_below_reorder_point": dc.inventory_position <= dc.s,
            "dc_unreserved_space_units": max(0, dc.S - dc.inventory_position),
            "suppliers": [{"name": supplier.name, "delivery_quantity_units": supplier.rate,
                           "interval_mode_days": supplier.interval,
                           # Distribution parameters only; never expose a future random draw.
                           "interval_min_days": supplier.interval - 1,
                           "interval_max_days": supplier.interval + 2} for supplier in self.suppliers],
            "controllable_supplier": self.suppliers[0].name if self.suppliers else None,
            "recent_event_window_days": 2,
            "recent_event_limit": 8,
            "recent_events": recent_events,
            "recent_action_outcomes": [_action_outcome(record) for record in self.history[-3:]],
        }

    def propose(self, decision, observation, context=None):
        """Preserve what was proposed and the exact evidence shown to the agents."""
        decision = decision if isinstance(decision, dict) else {"invalid_decision": repr(decision)}
        decision = _audit_value(decision)
        context = context or {}
        record = {
            "decision_id": f"decision_{len(self.history) + 1:04d}",
            "day": self.env.now,
            "tool_used": decision.get("tool_name"),
            "arguments": decision.get("kwargs", {}),
            "academic_justification": decision.get("academic_justification"),
            "observation": deepcopy(observation),
            "execution_observation": None,
            "retrieved_documents": _audit_value(context.get("retrieved_documents", [])),
            "negotiation_history": _audit_value(context.get("negotiation_history", [])),
            # Count completed replies, not agreement or measured reasoning quality.
            "revision_count": _audit_value(context.get("revision_count", 0)),
            "status": "proposed", "validation_status": None,
            "validation_scope": "Arguments, physical feasibility and factory-state freshness, not decision quality",
            "state_changed": None, "reassessment_required": False, "context_review": None,
            "applied_arguments": None, "reason": None, "lifecycle": [],
        }
        self.history.append(record)
        self._records[record["decision_id"]] = record
        self._transition(record, "proposed")
        return record

    def _transition(self, record, status, reason=None, day=None):
        record["status"], record["reason"] = status, reason
        record["lifecycle"].append({"day": self.env.now if day is None else day,
                                    "status": status, "reason": reason})

    def reject(self, record, reason):
        """Record an unexecutable proposal without introducing a fallback action."""
        if record["status"] == "proposed":
            record["validation_status"] = "rejected"
            record["state_changed"] = False
            self._transition(record, "rejected", str(reason))
        return record

    def _review_context(self, record):
        """Conservatively defer decisions when the observed factory regime changed.

        This compares two observations; it neither re-simulates nor decides an
        alternative action. Stock quantities are still checked by physical tools.
        """
        observed, current = record["observation"], record["execution_observation"]
        fields = ("factory_state", "factory_broken")
        missing = [field for field in fields if field not in observed]
        changed = {field: {"observed": observed.get(field), "current": current[field]}
                   for field in fields if field not in missing and observed[field] != current[field]}
        status = "unavailable" if missing else "stale" if changed else "matched"
        record["context_review"] = {
            "rule": "factory_operating_state_v1", "status": status,
            "observation_day": observed.get("timestamp_day"), "review_day": self.env.now,
            "changed_fields": changed, "missing_fields": missing,
        }
        record["reassessment_required"] = status == "stale"
        return status

    def execute(self, decision_id, expected_tool=None):
        """Validate the original proposal, then delegate to physical model methods.

        Original arguments are authoritative even if a tool library would coerce
        their types. The guard prevents executing the same decision twice.
        """
        record = self._records[decision_id]
        if record["status"] != "proposed":
            return record
        record["execution_observation"] = self.snapshot()
        tool_name, arguments = record["tool_used"], record["arguments"]
        fields = {
            "maintain_current_policy": set(),
            "dispatch_emergency_truck": {"qty", "expedited"},
            "adjust_supplier_capacity": {"new_rate"},
            "modify_safety_stock": {"new_s"},
        }
        if not isinstance(tool_name, str) or tool_name not in fields or (expected_tool is not None and expected_tool != tool_name):
            return self.reject(record, "Unknown or mismatched tool name.")
        if not isinstance(arguments, dict) or set(arguments) != fields[tool_name]:
            return self.reject(record, "Arguments must contain exactly the fields defined for this tool.")
        if not isinstance(record["academic_justification"], str) or not record["academic_justification"].strip():
            return self.reject(record, "A non-empty academic justification is required.")
        context_status = self._review_context(record)
        if context_status != "matched":
            return self.reject(record, "Decision context is " + context_status
                               + "; no action applied. A fresh observation and decision are required.")
        try:
            if tool_name == "maintain_current_policy":
                # Deliberate abstention still requires a reason and a current context.
                record["applied_arguments"] = {}
                record["state_changed"] = False
                record["validation_status"] = "accepted"
                self._transition(record, "accepted")
                self._transition(record, "executed")
                return record
            if tool_name == "dispatch_emergency_truck":
                # Acceptance is established by the departure event, not by scheduling.
                self.env.process(self.dc.emergency_dispatch(
                    arguments["qty"], arguments["expedited"], decision_id=decision_id,
                ))
                self._transition(record, "submitted")
                return record
            if tool_name == "adjust_supplier_capacity":
                if not self.suppliers:
                    return self.reject(record, "No controllable supplier is configured.")
                previous = self.suppliers[0].rate
                self.suppliers[0].rate = arguments["new_rate"]
                record["previous_arguments"] = {"new_rate": previous}
                record["applied_arguments"] = {"new_rate": self.suppliers[0].rate}
            else:
                previous = self.dc.s
                self.dc.s = arguments["new_s"]
                record["previous_arguments"] = {"new_s": previous}
                record["applied_arguments"] = {"new_s": self.dc.s}
        except (ValueError, TypeError) as error:
            return self.reject(record, error)
        record["state_changed"] = record["previous_arguments"] != record["applied_arguments"]
        record["validation_status"] = "accepted"
        self._transition(record, "accepted")
        self._transition(record, "executed")
        return record

    def refresh_action_outcomes(self):
        """Read physical shipment events after advancing SimPy, including arrivals."""
        for event in self.event_log[self._event_cursor:]:
            details = event.get("Shipment_Details", {})
            record = self._records.get(details.get("decision_id"))
            if record is None:
                continue
            status = details["status"]
            record["shipment_id"] = details["shipment_id"]
            if status == "rejected":
                record["validation_status"] = "rejected"
                record["state_changed"] = False
                self._transition(record, "rejected", details.get("reason"), event["Time"])
            elif status in ("accepted", "reduced"):
                record["state_changed"] = True  # Physical departure, not merely scheduling.
                record["validation_status"] = status
                record["applied_arguments"] = {"qty": details["dispatched_units"], "expedited": details["expedited"]}
                record["limiting_constraints"] = details.get("limiting_constraints", [])
                reason = "Quantity limited by: " + ", ".join(record["limiting_constraints"]) if status == "reduced" else None
                self._transition(record, status, reason, event["Time"])
                self._transition(record, "in_transit", reason, event["Time"])
            elif status == "arrived":
                self._transition(record, "executed", record["reason"], day=event["Time"])
        self._event_cursor = len(self.event_log)


def execute_audited_tool(tool_name, config):
    """Shared entry point for LangChain tools; require a previously logged proposal."""
    settings = config.get("configurable", {})
    interface, decision_id = settings.get("twin_interface"), settings.get("decision_id")
    if interface is None or decision_id not in interface._records:
        raise ValueError("Tool execution requires a TwinInterface and a recorded decision_id.")
    return interface.execute(decision_id, expected_tool=tool_name)
