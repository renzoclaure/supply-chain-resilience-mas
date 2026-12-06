"""Streamlit viewer for the existing supply-chain simulator.

The web layer starts one isolated CLI run and reads its audit files. It never
modifies the SimPy model, the agents, or the frozen paired A/B experiment.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from dotenv import dotenv_values
import streamlit as st

from experiments.metrics import calculate_outcomes
from web_demo_reporting import inventory_figure, nearby_events
from web_demo_runner import WebDemoRunner, read_json


PROJECT_ROOT = Path(__file__).resolve().parent


def server_api_key() -> str:
    """Read a server-side credential; never ask a visitor to submit a key."""
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        try:
            key = st.secrets.get("OPENAI_API_KEY", "")
        except FileNotFoundError:
            pass
    if not key:
        key = dotenv_values(PROJECT_ROOT / ".env").get("OPENAI_API_KEY") or ""
    key = str(key).strip()
    return "" if key == "replace_with_your_project_api_key" else key


@st.cache_resource
def runner() -> WebDemoRunner:
    """Share one concurrency gate between all viewers on this server."""
    return WebDemoRunner(PROJECT_ROOT)


def display_results(snapshot) -> None:
    summary = snapshot.summary
    if snapshot.status != "complete" or summary is None:
        st.info("Full-horizon outcomes are shown only after a completed run.")
        return

    service = (summary.get("metrics") or {}).get("service") or {}
    factory = (summary.get("metrics") or {}).get("factory") or {}
    columns = st.columns(4)
    columns[0].metric("Customer demand", f"{service.get('demand_units', 0)} units")
    columns[1].metric("Fulfilled", f"{service.get('fulfilled_units', 0)} units")
    columns[2].metric("Lost", f"{service.get('lost_units', 0)} units")
    fill = service.get("fill_rate_pct")
    columns[3].metric("Fill rate", "Not assessable" if fill is None else f"{fill:.1f}%")

    st.caption("These are results of this one run, not an A/B treatment effect.")
    st.write("Factory time (simulated days)")
    st.dataframe([{
        "Producing": factory.get("production_days"),
        "Starved": factory.get("starvation_days"),
        "Down": factory.get("breakdown_days"),
        "Blocked by finished-goods storage": factory.get("blocked_days"),
    }], hide_index=True, width="stretch")

    metadata = read_json(snapshot.run_dir / "run_metadata.json") if snapshot.run_dir else None
    if isinstance(metadata, dict) and metadata.get("parameters") and snapshot.events:
        try:
            outcome = calculate_outcomes(snapshot.events, metadata["parameters"], {
                "rolling_window_days": 5,
                "service_target_pct": 95.0,
                "sustained_observations": 3,
            })
        except (KeyError, TypeError, ValueError) as error:
            st.warning(f"Optional derived measures are unavailable: {error}")
        else:
            recovery = outcome["recovery"]
            cost = outcome["partial_cost"]
            st.write("Protocol-style derived measures for this run")
            st.write(f"Service-recovery status: **{recovery['status']}**")
            days = recovery["recovery_days_from_disruption"]
            if days is not None:
                st.write(f"Confirmed recovery time from disruption: **{days:g} simulated days**")
            st.write(f"Partial lost-sales and expedited-freight cost proxy: "
                     f"**USD {cost['partial_cost_proxy_usd']:,.0f}**")
            st.caption("The proxy is not total business cost. Bullwhip is not measurable "
                       "without an upstream purchase-order series.")

    st.download_button("Download run summary (JSON)",
                       data=json.dumps(summary, indent=2, ensure_ascii=False),
                       file_name="run_summary.json", mime="application/json")


def display_decisions(snapshot) -> None:
    if not snapshot.decisions:
        st.info("No MAS proposal has been recorded yet. The baseline has no agent decisions.")
        return

    decisions = snapshot.decisions
    labels = [f"{record.get('decision_id', '?')} · day {record.get('day', '?')} · "
              f"{record.get('tool_used', 'unknown')}" for record in decisions]
    selected = st.selectbox("Recorded decision", range(len(decisions)),
                            format_func=lambda index: labels[index])
    record = decisions[selected]
    columns = st.columns(3)
    columns[0].metric("Execution status", str(record.get("status", "unknown")))
    columns[1].metric("Physical state changed", str(record.get("state_changed", "unknown")))
    columns[2].metric("Reassessment required", str(record.get("reassessment_required", False)))
    st.write("**Requested action**", record.get("tool_used", "unknown"), record.get("arguments") or {})
    if record.get("applied_arguments") is not None:
        st.write("**Applied arguments**", record["applied_arguments"])
    if record.get("reason"):
        st.write("**Constraint or execution note:**", record["reason"])
    st.write("**Agent's final justification**")
    st.write(record.get("academic_justification") or "No justification was recorded.")

    with st.expander("Agent discussion and retrieved evidence"):
        for turn in record.get("negotiation_history") or []:
            st.write(str(turn))
        documents = record.get("retrieved_documents") or []
        if documents:
            st.write("**Retrieved policy text**")
            for document in documents:
                st.write(document.get("content", str(document)))

    if snapshot.events:
        st.pyplot(inventory_figure(snapshot.events, record), clear_figure=True)
        st.caption("The purple markers show proposal and assumed actuation times. "
                   "Nearby changes are observations, not proof that this decision caused them; "
                   "demand, suppliers, automatic replenishment and other decisions also operate.")
        observed = nearby_events(snapshot.events, record)
        if observed:
            st.write("Selected physical events during the following five simulated days")
            st.dataframe(observed[:40], hide_index=True, width="stretch")
            if len(observed) > 40:
                st.caption(f"{len(observed) - 40} additional matching events are in the event trace.")
        else:
            st.caption("No selected customer, loss or shipment events occurred in this interval.")
    else:
        st.info("The physical event trace and decision-centered plot appear after a complete run.")


def display_session(snapshot) -> None:
    """Render only recorded evidence; the caller controls refresh cadence."""
    summary = snapshot.summary or {}
    if snapshot.status == "running":
        simulated_day = summary.get("simulated_until_day")
        horizon = summary.get("requested_horizon_days") or 50
        st.info(f"Simulation running · stage: {summary.get('stage', 'preparing policy index')}")
        if isinstance(simulated_day, (int, float)):
            st.progress(min(max(simulated_day / horizon, 0.0), 1.0),
                        text=f"Simulated day {simulated_day:.1f} of {horizon}")
    elif snapshot.status == "complete":
        st.success("The simulation completed its full horizon and saved its results.")
    else:
        st.error("This session did not complete. Review the activity and audit status below; "
                 "do not treat it as a full-horizon result.")

    st.caption(f"Session: {snapshot.session_dir.name} · "
               f"treatment: {summary.get('treatment', 'not recorded yet')} · "
               f"seed: {summary.get('seed', 'not recorded yet')}")
    live_tab, inventory_tab, decisions_tab, results_tab = st.tabs(
        ["Live activity", "Inventory", "Decisions and observed impact", "Results"])
    with live_tab:
        agent_lines = [line for line in snapshot.activity.splitlines()
                       if any(role in line for role in ("[Risk Agent]", "[Logistics Agent]",
                                                        "[Procurement Agent]", "[Orchestrator]"))]
        if agent_lines:
            st.write("**Recent agent activity**")
            st.code("\n".join(agent_lines[-12:]), language=None)
        st.write("**Recent simulator and agent output**")
        st.code(snapshot.activity or "Waiting for the simulator to print its first event...",
                language=None)
        if snapshot.summary and snapshot.summary.get("error"):
            st.write("**Audited failure details**")
            st.json(snapshot.summary["error"])
    with inventory_tab:
        if snapshot.events:
            st.pyplot(inventory_figure(snapshot.events), clear_figure=True)
            st.caption("Measured inventory trajectories and lost-sale markers from the saved SimPy event trace.")
        else:
            st.info("The inventory chart is created when the complete event trace is saved.")
    with decisions_tab:
        display_decisions(snapshot)
    with results_tab:
        display_results(snapshot)


@st.fragment(run_every="2s")
def display_live_session(session_dir: Path) -> None:
    """Poll an active run, then switch to a static full-page view on completion."""
    snapshot = runner().snapshot(session_dir)
    if snapshot.status != "running":
        st.rerun()
    display_session(snapshot)


def main() -> None:
    st.set_page_config(page_title="Supply-chain AI thesis demonstration", layout="wide")
    st.title("Supply-chain resilience · thesis demonstration")
    st.caption("A research demonstrator using the existing SimPy digital twin and, optionally, "
               "OpenAI-powered LangGraph agents. It is not a live industrial system.")

    demo_runner = runner()
    key = server_api_key()
    with st.sidebar:
        st.header("Start a simulation")
        seed = st.number_input("Physical random seed", min_value=0, max_value=2**32 - 1,
                               value=42, step=1, help="Use the same seed to repeat physical random inputs.")
        treatment = st.radio("Controller", ("mas", "baseline"),
                             format_func=lambda value: "MAS + existing heuristic" if value == "mas"
                             else "Existing heuristic only")
        st.caption("MAS runs make billable OpenAI requests. The baseline does not call the model.")
        if treatment == "mas" and not key:
            st.warning("The server owner must configure OPENAI_API_KEY before MAS runs are enabled.")
        running = demo_runner.is_running()
        if running:
            st.info("One demonstration is already running. Concurrent runs are disabled.")
        if st.button("Start simulation", type="primary",
                     disabled=running or (treatment == "mas" and not key),
                     width="stretch"):
            try:
                session = demo_runner.start(int(seed), treatment, api_key=key)
            except (OSError, RuntimeError, ValueError) as error:
                st.error(f"Could not start the demonstration: {error}")
            else:
                st.session_state["selected_session"] = session.name
                st.rerun()

        sessions = demo_runner.sessions()
        if sessions:
            session_names = [path.name for path in sessions]
            if st.session_state.get("selected_session") not in session_names:
                st.session_state["selected_session"] = session_names[0]
            selected_name = st.selectbox("Review a demonstration session", session_names,
                                         key="selected_session")
        else:
            selected_name = None
        st.caption("Runs are saved under outputs/web_demo/ and are separate from the thesis A/B dataset.")

    if selected_name is None:
        st.info("Choose a controller and start a run. No API key is needed for the baseline.")
        return
    session_dir = demo_runner.output_root / selected_name
    snapshot = demo_runner.snapshot(session_dir)
    if snapshot.status == "running":
        display_live_session(session_dir)
    else:
        display_session(snapshot)


if __name__ == "__main__":
    main()
