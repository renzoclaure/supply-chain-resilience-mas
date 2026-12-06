# main.py

import os
import json
import argparse
from datetime import datetime, timezone
from pathlib import Path

# Resolve OpenMP conflict between HuggingFace and Matplotlib on Windows
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"

import simpy
import pandas as pd

# Import our local modules
from config import *
import config
from digital_twin.randomness import create_random_streams
from ai_layer.twin_interface import TwinInterface
from run_audit import RunAudit
from digital_twin.telemetry import (
    simulation_log, export_ai_alerts, plot_inventory, calculate_service_metrics, log_event,
    export_run_metadata,
)
from digital_twin.models import Supplier, Manufacturer, DistributionCenter, Customer, factory_disaster



def main(seed=DEFAULT_SEED, output_root="outputs", *, treatment="mas", show_plot=True):
    if treatment not in ("baseline", "mas"):
        raise ValueError("treatment must be baseline or mas.")
    streams = create_random_streams(seed)
    run_name = datetime.now(timezone.utc).strftime(treatment + "_run_%Y%m%d_%H%M%S_%f")
    output_dir = Path(output_root) / run_name
    os.makedirs(output_dir, exist_ok=False)
    # The observer records failures even during model/database initialization.
    # The physical setup and event loop remain below, in their original order.
    with RunAudit(output_dir, seed, SIM_DAYS) as audit:
        audit.data["treatment"] = treatment
        _run_simulation(seed, streams, output_dir, audit, treatment=treatment, show_plot=show_plot)
    print(f"Run status: complete. Summary saved to: {audit.path.resolve()}")
    return output_dir


def _run_simulation(seed, streams, output_dir, audit, *, treatment="mas", show_plot=True):
    """Run the existing twin; audit only observes its lifecycle and wall time."""
    export_run_metadata(output_dir / "run_metadata.json", seed,
                        {name: value for name, value in vars(config).items() if name.isupper()})
    print(f"Physical simulation seed: {seed}. Run outputs: {output_dir.resolve()}")
    # The baseline uses the same physical setup and automatic DC policy below.
    # It must not import models, embeddings or the vector database.
    execution_tools = {}
    if treatment == "mas":
        from ai_layer.agents import (
            ai_orchestrator, dispatch_emergency_truck, adjust_supplier_capacity, modify_safety_stock,
            maintain_current_policy, cognitive_configuration,
        )
        audit.data["cognitive_configuration"] = cognitive_configuration()
        execution_tools = {
            "dispatch_emergency_truck": dispatch_emergency_truck,
            "adjust_supplier_capacity": adjust_supplier_capacity,
            "modify_safety_stock": modify_safety_stock,
            "maintain_current_policy": maintain_current_policy,
        }
    else:
        audit.data["cognitive_configuration"] = {"provider": None, "controller": "fixed_sS_and_supplier_lots"}
    audit.checkpoint("physical_setup")
    # A repeated invocation in the same Python process starts a fresh event log.
    simulation_log.clear()
    # 1. Environment Setup
    env = simpy.Environment()
    audit.env = env

    # 2. Containers (Warehouses)
    rm_inv = simpy.Container(env, init=RM_INIT)
    fg_inv = simpy.Container(env, init=FG_INIT)
    dc_inv = simpy.Container(env, init=SAFETY_STOCK, capacity=MAX_CAPACITY)

    # 3. Actors (Dependency Injection)
    dc = DistributionCenter(env, fg_inv, rm_inv, dc_inv, SAFETY_STOCK, MAX_CAPACITY, TRUCK_CAPACITY)
    p1 = Supplier(env, "Alpha", rate=SUPPLIER_ALPHA_QUANTITY, interval=SUPPLIER_ALPHA_INTERVAL,
                  rm_inv=rm_inv, fg_inv=fg_inv, dc_inv=dc_inv, rng=streams["supplier_alpha"])
    p2 = Supplier(env, "Beta", rate=SUPPLIER_BETA_QUANTITY, interval=SUPPLIER_BETA_INTERVAL,
                  rm_inv=rm_inv, fg_inv=fg_inv, dc_inv=dc_inv, rng=streams["supplier_beta"])
    fab = Manufacturer(env, "Main_Plant", unit_time=PRODUCTION_DAYS_PER_UNIT,
                       rm_inv=rm_inv, fg_inv=fg_inv, dc_inv=dc_inv)
    cli = Customer(env, dc_inv, rm_inv, fg_inv,
                   arrival_rng=streams["customer_arrivals"], quantity_rng=streams["customer_quantities"],
                   mean_interval=DEMAND_MEAN_INTERVAL_DAYS,
                   min_units=DEMAND_MIN_UNITS, mode_units=DEMAND_MODE_UNITS, max_units=DEMAND_MAX_UNITS)
    interface = TwinInterface(fab, dc, [p1, p2], simulation_log)

    def save_decisions(*, force=False):
        # Save proposals and receipts together; never replace a proposal with its outcome.
        if interface.history or force:
            with open(output_dir / "ai_decisions_log.json", "w", encoding="utf-8") as handle:
                json.dump(interface.history, handle, indent=2, allow_nan=False)

    # 4. Stress Testing (The Disruption)
    env.process(factory_disaster(env, fab, DISASTER_START, DISASTER_DURATION, rm_inv, fg_inv, dc_inv))

    # 5. Step-by-step execution and LangGraph entry point
    print(f"\nSTARTING {treatment.upper()} SIMULATION IN STEP-BY-STEP MODE...\n")
    
    pending_reassessment_id = None
    for day in range(SIM_DAYS):
        audit.checkpoint("simulation")
        # Observe on absolute calendar days. After a 0.5-day action delay,
        # only 0.5 day remains to the next boundary; alerts still cover the
        # full [day, day + 1) window, including events during that delay.
        env.run(until=day + 1)
        interface.refresh_action_outcomes()
        save_decisions()
        if env.now >= SIM_DAYS:
            break  # No new decision can take effect within the remaining horizon.
        if treatment == "baseline":
            continue  # Normal DC replenishment remains active; no AI interventions.
        
        # Evaluate alerts from the current observation window.
        alert_detected = False
        for log in simulation_log:
            # Consider only events from the last simulated calendar day.
            if day <= log['Time'] < day + 1:
                if "STOCKOUT" in log['Event'] or "DISRUPTION" in log['Event']:
                    alert_detected = True
                    break 
        # ----------------------------------------------------------------------
        
        # Trigger the LangGraph pause
        if alert_detected or pending_reassessment_id:
            # A stale proposal is never retried with its old arguments. At most
            # one fresh graph cycle runs at each daily observation, even if a
            # new stockout and a pending reassessment coincide.
            trigger = "stale-decision reassessment" if pending_reassessment_id else "new alert"
            print("\n" + "="*80)
            print(f"⏸️ DECISION REVIEW ON DAY {day + 1} ({trigger}): Calling AI Orchestrator...")
            print("="*80 + "\n")
            
            # 1. Prepare State for AI
            snapshot = interface.snapshot()
            
            initial_state = {
                "environment_snapshot": snapshot,
                "negotiation_history": [],
                "contingency_guidelines": "",
                "retrieved_documents": [],
                "revision_count": 0,
                "final_action": {}
            }
            
            # 2. Dependency Injection: Pass SimPy objects directly to LangGraph Tools
            runnable_config = {
                "configurable": {
                    "simpy_dc": dc,
                    "simpy_fab": fab,
                    "simpy_p1": p1,
                    "twin_interface": interface,
                }
            }
            
            # 3. Invoke the Cognitive Layer
            with audit.cognitive_cycle(env.now) as cycle:
                final_state = ai_orchestrator.invoke(initial_state, config=runnable_config)
            decision = final_state.get("final_action", {})
            
            print(f"\n🧠 [AI Decision Formulated]: {decision}\n")

            record = interface.propose(decision, snapshot, final_state)
            cycle["decision_id"] = record["decision_id"]
            record["trigger"] = trigger
            record["reassessment_of"] = pending_reassessment_id
            runnable_config["configurable"]["decision_id"] = record["decision_id"]
            save_decisions()
            
            # 4. Assumed operational delay, not measured LLM computation time.
            # This parameter needs justification/sensitivity analysis in the thesis.
            audit.checkpoint("actuation")
            print(f"⏳ Day {env.now:.2f} | Management is processing the decision (0.5 days penalty)...")
            env.run(until=env.now + 0.5) 
            
            # Re-read state after the delay; stock may have changed since reasoning.
            interface.refresh_action_outcomes()
            record["execution_observation"] = interface.snapshot()
            tool_name = record["tool_used"]
            selected_tool = execution_tools.get(tool_name) if isinstance(tool_name, str) else None
            if selected_tool is None:
                interface.reject(record, "Unknown or missing tool name.")
            else:
                try:
                    selected_tool.invoke(record["arguments"], config=runnable_config)
                except (ValueError, TypeError) as error:
                    # Malformed arguments are an auditable rejection, not a fallback.
                    interface.reject(record, f"Tool argument validation failed: {error}")
            pending_reassessment_id = record["decision_id"] if record["reassessment_required"] else None
            save_decisions()
            print(f"Decision receipt: {record['status']}; state_changed={record['state_changed']}.")
            if record["reason"]:
                print(f"Reason: {record['reason']}")
            if pending_reassessment_id:
                print("A fresh decision is scheduled for the next daily observation, if within the horizon.")
                
            print("\n▶️ RESUMING SIMULATION...\n")
            # The loop continues to day+2.

    # Capture the actual simulated days (in case it broke early)
    actual_simulated_days = env.now
    # Preserve the observation horizon and unfinished batch in the event report.
    log_event(env.now, "Simulation End", 0, rm_inv.level, fg_inv.level, dc_inv.level,
              factory_state=fab.state, wip_units=fab.wip_units,
              remaining_processing_days=fab.remaining_processing_days)
    
    # 6. Reports and Exports
    audit.checkpoint("exports")
    save_decisions(force=True)  # An empty baseline decision log is explicit evidence.
    with open(output_dir / "simulation_events.json", "w", encoding="utf-8") as handle:
        json.dump(simulation_log, handle, indent=2, allow_nan=False)
    export_ai_alerts(simulation_log, filename=output_dir / "ai_agent_events.json")
    
    df = pd.DataFrame(simulation_log)
    df.to_excel(output_dir / "supply_chain_report.xlsx", index=False)
    print(f"\nSupply-chain report saved to: {output_dir / 'supply_chain_report.xlsx'}")

    # Requested demand is measured independently from fulfilled and lost units.
    service_metrics = calculate_service_metrics(simulation_log)
    successful_sales = service_metrics["fulfilled_units"]
    lost_sales = service_metrics["lost_units"]
    total_demand = service_metrics["demand_units"]
    fill_rate = service_metrics["fill_rate_pct"]
    # State durations include intervals still open at the observation horizon.
    factory_metrics = fab.get_time_metrics()
    utilization = factory_metrics["utilization_pct"]

    print(f"\n--- PERFORMANCE REPORT (Days 0 to {actual_simulated_days:.2f}) ---")
    print(f"Total Customer Demand: {total_demand} units")
    print(f"Fulfilled Sales: {successful_sales} units")
    print(f"Lost Sales: {lost_sales} units")
    fill_rate_label = f"{fill_rate:.2f}%" if fill_rate is not None else "N/A (no demand)"
    print(f"Service Level (Fill Rate): {fill_rate_label}")

    print(f"\n--- PRODUCTIVITY ANALYSIS ---")
    print(f"Productive Processing Time: {factory_metrics['production_days']:.2f} days")
    print(f"Total Idle Time (Starvation): {factory_metrics['starvation_days']:.2f} days")
    print(f"Breakdown Time: {factory_metrics['breakdown_days']:.2f} days")
    print(f"Waiting for Finished-Goods Storage: {factory_metrics['blocked_days']:.2f} days")
    print(f"Work in Process at End: {fab.wip_units} units")
    utilization_label = f"{utilization:.2f}%" if utilization is not None else "N/A (no elapsed time)"
    print(f"Plant Utilization: {utilization_label}")

    # Generate Final Chart
    plot_inventory(df, filename=output_dir / "inventory_plot.png", show=show_plot)
    audit.set_metrics(service=service_metrics, factory=factory_metrics)


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(description="Run the restored SimPy digital twin with AI decisions.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED,
                        help="Seed for physical random streams (default: %(default)s).")
    parser.add_argument("--output-root", default="outputs",
                        help="Parent directory for a separate output folder per run.")
    parser.add_argument("--treatment", choices=("baseline", "mas"), default="mas",
                        help="Use the existing heuristic alone, or add the MAS (default).")
    plot_group = parser.add_mutually_exclusive_group()
    plot_group.add_argument("--show", action="store_true",
                            help="Open the inventory plot after saving it; close the window to return.")
    plot_group.add_argument("--no-show", action="store_true",
                            help="Save the plot without opening a window (the default).")
    return parser.parse_args(argv)

if __name__ == "__main__":
    arguments = parse_arguments()
    main(seed=arguments.seed, output_root=arguments.output_root, treatment=arguments.treatment,
         show_plot=arguments.show)
