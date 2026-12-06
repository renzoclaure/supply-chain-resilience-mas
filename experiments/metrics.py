"""Post-run measurements from actual events, never alternative physical dynamics."""

import math

from digital_twin.telemetry import calculate_service_metrics


def service_recovery(events, parameters, measurement):
    """First confirmed service recovery after an observed breach and repair.

    Full rolling windows use [day-window, day), evaluated on integer days.
    No-demand windows cannot prove recovery. This is a project-specific
    operational definition, not a universally validated recovery-time metric.
    """
    start, horizon = parameters["DISASTER_START"], parameters["SIM_DAYS"]
    repair = start + parameters["DISASTER_DURATION"]
    window = measurement["rolling_window_days"]
    target = measurement["service_target_pct"]
    sustained = measurement["sustained_observations"]
    if type(window) is not int or window < 1 or type(sustained) is not int or sustained < 1:
        raise ValueError("Window and sustained observation count must be positive integers.")
    if not math.isfinite(target) or not 0 < target <= 100:
        raise ValueError("Service target must be in (0, 100].")
    windows, first_breach, confirmation, streak = [], None, None, 0
    for day in range(math.ceil(start + window), math.floor(horizon) + 1):
        subset = [row for row in events if day - window <= row["Time"] < day]
        service = calculate_service_metrics(subset)
        fill = service["fill_rate_pct"]
        windows.append({"day": day, **service})
        if fill is not None and fill < target and first_breach is None:
            first_breach = day
        eligible = first_breach is not None and day >= repair and fill is not None and fill >= target
        streak = streak + 1 if eligible else 0
        if confirmation is None and streak >= sustained:
            confirmation = day  # Do not backdate to the first of the three observations.
    if confirmation is not None:
        status = "recovered"
    elif first_breach is not None:
        status = "not_recovered_by_horizon"
    elif any(row["fill_rate_pct"] is not None for row in windows):
        status = "no_observed_breach"
    else:
        status = "not_assessable"
    return {
        "status": status, "first_breach_day": first_breach, "confirmation_day": confirmation,
        "recovery_days_from_disruption": confirmation - start if confirmation is not None else None,
        "followup_days": horizon - start,
        "later_breach_observed": confirmation is not None and any(
            row["day"] > confirmation and row["fill_rate_pct"] is not None and row["fill_rate_pct"] < target
            for row in windows),
        "rolling_service": windows,
    }


def calculate_outcomes(events, parameters, measurement):
    horizon = parameters["SIM_DAYS"]
    if not events or events[-1]["Event"] != "Simulation End" or events[-1]["Time"] != horizon:
        raise ValueError("Full-horizon events ending with Simulation End are required.")
    if any(not math.isfinite(row["Time"]) or not 0 <= row["Time"] <= horizon for row in events):
        raise ValueError("Event times must be within the run horizon.")
    if any(a["Time"] > b["Time"] for a, b in zip(events, events[1:])):
        raise ValueError("Events must retain chronological order.")
    service = calculate_service_metrics(events)
    expedited = [row for row in events
                 if row["Event"].startswith(("EMERGENCY IN TRANSIT", "IN TRANSIT:"))
                 and row.get("Shipment_Details", {}).get("expedited") is True]
    unit_cost, trip_cost = parameters["COST_PER_LOST_SALE"], parameters["EXPEDITE_SHIPPING_COST"]
    if any(type(value) not in (int, float) or not math.isfinite(value) or value < 0
           for value in (unit_cost, trip_cost)):
        raise ValueError("Cost assumptions must be finite and non-negative.")
    lost_cost, freight_cost = service["lost_units"] * unit_cost, len(expedited) * trip_cost
    return {
        "service": service,
        "recovery": service_recovery(events, parameters, measurement),
        "partial_cost": {
            "lost_sales_proxy_usd": lost_cost, "expedited_departures": len(expedited),
            "expedited_freight_proxy_usd": freight_cost,
            "partial_cost_proxy_usd": lost_cost + freight_cost,
            "scope": "Assumed USD: lost units times configured unit cost, plus a charge per actual "
                     "expedited departure. Excludes normal transport, purchases, holding, repairs, "
                     "LLM/API cost and undefined SLA penalties. Not total economic impact.",
        },
        "bullwhip_ratio": None,
        "bullwhip_status": "not_measurable_without_upstream_order_series",
    }


def exogenous_inputs(events):
    """Compare customer time/quantity and supplier arrival times, not changed lots."""
    return {
        "customer_demand": [(row["Time"], row["Quantity"]) for row in events if row["Event"] == "Customer Demand"],
        "supplier_alpha_arrivals": [row["Time"] for row in events if row["Event"] == "Delivery Supplier Alpha"],
        "supplier_beta_arrivals": [row["Time"] for row in events if row["Event"] == "Delivery Supplier Beta"],
    }


def verify_pair(baseline, mas):
    """Reject comparisons of incomplete runs, changed code/settings or input traces."""
    for run, treatment in ((baseline, "baseline"), (mas, "mas")):
        summary, metadata = run["summary"], run["metadata"]
        if summary["status"] != "complete" or summary.get("treatment") != treatment:
            raise ValueError("Each pair needs one complete baseline and one complete MAS run.")
        if summary["seed"] != metadata["seed"] or summary["simulated_until_day"] != metadata["parameters"]["SIM_DAYS"]:
            raise ValueError("Run identity or horizon does not match its metadata.")
    for key in ("seed", "parameters", "random_stream_version", "random_streams", "source_sha256"):
        if baseline["metadata"][key] != mas["metadata"][key]:
            raise ValueError(f"Pair metadata differs: {key}.")
    if baseline["summary"]["dependency_versions"] != mas["summary"]["dependency_versions"]:
        raise ValueError("Pair dependency versions differ.")
    if exogenous_inputs(baseline["events"]) != exogenous_inputs(mas["events"]):
        raise ValueError("Pair exogenous input traces differ.")


def paired_differences(baseline, mas):
    """MAS minus baseline; recovery difference exists only for two recovered runs."""
    recovery_a = baseline["recovery"]["recovery_days_from_disruption"]
    recovery_b = mas["recovery"]["recovery_days_from_disruption"]
    fill_a, fill_b = baseline["service"]["fill_rate_pct"], mas["service"]["fill_rate_pct"]
    return {
        "fill_rate_percentage_points": fill_b - fill_a if fill_a is not None and fill_b is not None else None,
        "lost_units": mas["service"]["lost_units"] - baseline["service"]["lost_units"],
        "partial_cost_proxy_usd": mas["partial_cost"]["partial_cost_proxy_usd"] - baseline["partial_cost"]["partial_cost_proxy_usd"],
        "recovery_days_recovered_pairs_only": recovery_b - recovery_a if recovery_a is not None and recovery_b is not None else None,
    }
