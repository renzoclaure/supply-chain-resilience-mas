# digital_twin/telemetry.py

"""Event recording, service measurement, and exports for the SimPy digital twin.

Customer Demand records requested units. Successful Sale records fulfilled
units, including partial fulfilment. STOCKOUT records only unfulfilled units.

"""

import json


def export_run_metadata(filename, seed, parameters):
    """Save physical settings and code identity without reading credentials."""
    import hashlib
    from importlib.metadata import version
    from pathlib import Path
    import platform
    from .randomness import STREAM_NAMES, STREAM_VERSION

    project = Path(__file__).resolve().parents[1]
    sources = ("main.py", "config.py", "run_audit.py", "digital_twin/models.py",
               "digital_twin/telemetry.py", "digital_twin/randomness.py",
               "ai_layer/twin_interface.py", "ai_layer/agents.py",
               "ai_layer/policy_store.py", "ai_layer/decision_schema.py",
               "build_vector_db.py", "contingency_manual.txt")
    metadata = {
        "scope": "Physical inputs; not proof of run completion or deterministic AI responses",
        "seed": seed, "random_stream_version": STREAM_VERSION,
        "random_streams": list(STREAM_NAMES), "parameters": parameters,
        "python_version": platform.python_version(), "simpy_version": version("simpy"),
        "source_sha256": {
            name: hashlib.sha256((project / name).read_bytes()).hexdigest() for name in sources
        },
    }
    with open(filename, "w", encoding="utf-8") as handle:
        json.dump(metadata, handle, indent=2, allow_nan=False)

#  Global list to capture data
simulation_log = []

def log_event(time, event_name, quantity, rm_stock, factory_stock, dc_stock,
              *, factory_state=None, wip_units=None, remaining_processing_days=None,
              shipment_details=None):
    """Record units and simulated days, with optional factory state for auditing."""
    record = {
        'Time': time,
        'Event': event_name,
        'Quantity': quantity,
        'RM_Stock': rm_stock,
        'Factory_Stock': factory_stock,
        'DC_Stock': dc_stock
    }
    if factory_state is not None:
        record.update({
            "Factory_State": factory_state,
            "WIP_Units": wip_units,
            "Remaining_Processing_Days": remaining_processing_days,
        })
    if shipment_details is not None:
        record["Shipment_Details"] = shipment_details
    simulation_log.append(record)


def calculate_service_metrics(log_data):
    """Measure unit-based service and verify demand conservation.

    Every requested unit must be either fulfilled or lost (no customer backlogs).
    Fill rate is undefined, represented by None, when no demand was observed.
    This function expects the event convention documented at module level.
    """
    quantities = {"Customer Demand": 0, "Successful Sale": 0, "STOCKOUT": 0}
    for record in log_data:
        if record["Event"] in quantities:
            quantities[record["Event"]] += record["Quantity"]

    demand = quantities["Customer Demand"]
    fulfilled = quantities["Successful Sale"]
    lost = quantities["STOCKOUT"]
    if demand != fulfilled + lost:
        raise ValueError("Demand must equal fulfilled units plus lost units.")
    return {
        "demand_units": demand,
        "fulfilled_units": fulfilled,
        "lost_units": lost,
        "fill_rate_pct": 100 * fulfilled / demand if demand else None,
    }

def export_ai_alerts(log_data, filename="outputs/ai_agent_events.json"): # Export the AI alerts to a JSON file
    critical_events = [] # List to store the critical events
    for record in log_data:
        event = record['Event'] # Event is the event name
        if "STOCKOUT" in event or "DISRUPTION" in event:
            event_type = "DC_STOCKOUT" if "STOCKOUT" in event else "PRODUCTION_HALT" # Event type is the event type
            severity = "HIGH" if "STOCKOUT" in event else "CRITICAL" # Severity is the severity level

            ai_event = {
                "timestamp_day": round(record['Time'], 2),
                "alert_type": event_type,
                "severity_level": severity,
                "event_detail": event,
                "impact_units": record['Quantity'],
                "supply_chain_state": {
                    "available_raw_material": record['RM_Stock'],
                    "factory_finished_goods": record['Factory_Stock'],
                    "dc_finished_goods": record['DC_Stock']
                }
            }
            critical_events.append(ai_event)

    with open(filename, 'w', encoding='utf-8') as f: # Open the file to write the critical events
        json.dump(critical_events, f, indent=4, ensure_ascii=False)
    print(f"\n🤖 [AI INTEGRATION] {len(critical_events)} critical alerts exported to '{filename}'.")

def plot_inventory(df, filename="outputs/inventory_plot.png", *, show=True):
    """Save the same inventory figure, with optional interactive display.

    Batch mode uses an explicit non-GUI canvas without changing the global
    backend or importing pyplot. Individual runs retain interactive display.
    """
    if show:
        import matplotlib.pyplot as plt
        figure, axes = plt.subplots(figsize=(14, 7))
    else:
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        figure = Figure(figsize=(14, 7))
        FigureCanvasAgg(figure)
        axes = figure.subplots()
    axes.step(df['Time'], df['RM_Stock'], where='post', label='Raw Material Inventory', color='blue', alpha=0.4, ls='--')
    axes.step(df['Time'], df['Factory_Stock'], where='post', label='Factory Inventory', color='orange', alpha=0.8)
    axes.step(df['Time'], df['DC_Stock'], where='post', label='Distribution Center Inventory', color='green', linewidth=2.5)
    
    stockouts = df[df['Event'] == 'STOCKOUT'] # Stockouts are the events where the event is a stockout  (lost sale)
    if not stockouts.empty:
        axes.scatter(stockouts['Time'], [0]*len(stockouts), color='red', marker='X', s=100, label='LOST SALE (DC)', zorder=5)

    axes.set_title('Supply Chain Digital Twin: End-to-End Visibility & Resilience', fontsize=14)
    axes.set_xlabel('Simulation Days', fontsize=12)
    axes.set_ylabel('Units in Stock', fontsize=12)
    axes.legend(loc='upper left')
    axes.grid(True, linestyle=':', alpha=0.6)
    figure.savefig(filename)
    if show:
        plt.show()
        plt.close(figure)
    else:
        figure.clear()
