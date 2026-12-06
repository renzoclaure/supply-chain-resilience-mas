"""Read-only figures and event excerpts for the Streamlit demonstration.

These views describe recorded states after a decision. They do not estimate
what would have happened without that decision.
"""

from __future__ import annotations

from matplotlib.figure import Figure


INVENTORIES = (
    ("RM_Stock", "Factory raw material", "#64748b"),
    ("Factory_Stock", "Factory finished goods", "#df8b21"),
    ("DC_Stock", "Distribution center", "#14805e"),
)


def inventory_rows(events: list[dict]) -> list[dict]:
    """Keep only SimPy records with all inventory measurements present."""
    return [row for row in events if "Time" in row
            and all(field in row for field, _, _ in INVENTORIES)]


def inventory_figure(events: list[dict], decision: dict | None = None) -> Figure:
    """Mark breakdown and actuation times on the observed inventory trace."""
    figure = Figure(figsize=(11, 4.5), layout="constrained")
    axes = figure.subplots()
    rows = inventory_rows(events)
    if not rows:
        axes.text(0.5, 0.5, "Inventory trace is available after a complete run.",
                  ha="center", va="center", transform=axes.transAxes)
        return figure

    days = [row["Time"] for row in rows]
    for field, label, color in INVENTORIES:
        axes.step(days, [row[field] for row in rows], where="post",
                  label=label, color=color, linewidth=2 if field == "DC_Stock" else 1.5)
    stockouts = [row for row in rows if row.get("Event") == "STOCKOUT"]
    if stockouts:
        axes.scatter([row["Time"] for row in stockouts], [0] * len(stockouts),
                     color="#c72f38", marker="x", label="Lost sale", zorder=4)
    # Explicit line segments also work in the verified Windows Matplotlib build.
    maximum_stock = max(row[field] for row in rows for field, _, _ in INVENTORIES)
    vertical_limit = max(1, maximum_stock * 1.05)
    for boundary in (15, 25):
        axes.plot([boundary, boundary], [0, vertical_limit], color="#c72f38",
                  linestyle=":", linewidth=1.1,
                  label="Factory stoppage bounds" if boundary == 15 else None)
    if decision is not None:
        day = float(decision["day"])
        axes.plot([day, day], [0, vertical_limit], color="#6b46c1",
                  linestyle="--", label="Proposal")
        axes.plot([day + 0.5, day + 0.5], [0, vertical_limit], color="#6b46c1",
                  linestyle=":", label="End of assumed actuation delay")
        axes.set_xlim(max(0, day - 3), min(max(days), day + 6))
    else:
        axes.set_xlim(min(days), max(days))
    axes.set_xlabel("Simulation day")
    axes.set_ylabel("Units in stock")
    axes.grid(alpha=0.2)
    axes.legend(loc="upper right", fontsize=8, ncol=2)
    return figure


def nearby_events(events: list[dict], decision: dict, days_after: float = 5) -> list[dict]:
    """Select relevant observed events, not an attributed treatment effect."""
    start = float(decision["day"])
    end = start + days_after
    relevant = []
    for row in events:
        event = str(row.get("Event", ""))
        time = row.get("Time")
        if (isinstance(time, (int, float)) and start <= time <= end
                and (event in ("STOCKOUT", "Customer Demand", "Successful Sale")
                     or any(word in event for word in ("Shipment", "EMERGENCY", "DISRUPTION", "RECOVERY")))):
            relevant.append({"Day": round(time, 2), "Event": event,
                             "Units": row.get("Quantity", 0)})
    return relevant
