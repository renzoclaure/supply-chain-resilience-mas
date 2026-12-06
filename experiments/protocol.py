"""Predeclared, bounded experiment choices, independent of model clients."""

import hashlib
from pathlib import Path

PROTOCOL_VERSION = "paired-ab-v4-openai-isolated-io-retry"
DEFAULT_SEEDS = tuple(range(100, 110))
MEASUREMENT = {"rolling_window_days": 5, "service_target_pct": 95.0,
               "sustained_observations": 3}


def source_fingerprints():
    root = Path(__file__).resolve().parents[1]
    sources = ("main.py", "config.py", "run_audit.py", "digital_twin/models.py",
               "digital_twin/randomness.py", "digital_twin/telemetry.py", "ai_layer/agents.py",
               "ai_layer/twin_interface.py", "ai_layer/decision_schema.py", "ai_layer/policy_store.py",
               "contingency_manual.txt", "io_utils.py", "experiments/protocol.py", "experiments/metrics.py",
               "experiments/ab.py", "experiments/reporting.py")
    return {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in sources}


def make_plan(seeds=DEFAULT_SEEDS, *, mode="paired", extra_mas_repeats=2):
    seeds = list(seeds)
    if not seeds or any(type(seed) is not int for seed in seeds) or len(set(seeds)) != len(seeds):
        raise ValueError("Provide distinct integer seeds.")
    if mode not in ("baseline", "paired"):
        raise ValueError("mode must be baseline or paired.")
    if type(extra_mas_repeats) is not int or not 0 <= extra_mas_repeats <= 2:
        raise ValueError("Extra first-seed MAS repeats must be 0, 1 or 2.")
    runs = []
    for index, seed in enumerate(seeds):
        # Prespecified alternating order; no selection based on outcomes.
        treatments = ("baseline",) if mode == "baseline" else (
            ("baseline", "mas") if index % 2 == 0 else ("mas", "baseline"))
        runs.extend({"seed": seed, "treatment": treatment, "replicate": 1} for treatment in treatments)
    if mode == "paired":
        runs.extend({"seed": seeds[0], "treatment": "mas", "replicate": repeat + 2}
                    for repeat in range(extra_mas_repeats))
    return {
        "protocol_version": PROTOCOL_VERSION, "mode": mode, "seeds": seeds,
        "measurement": dict(MEASUREMENT), "runs": runs,
        "baseline": "Unchanged supplier lots and original automatic DC (s,S) replenishment.",
        "comparison_scope": "MAS interventions added to the same physical heuristic; not every ERP, "
                            "not a RAG or multi-agent ablation.",
        "actuation_delay_scope": "MAS interventions retain 0.5 simulated day delay. Baseline has no "
                                 "additional management action; physical replenishment is identical.",
        "retries": "No automatic run replacement. SDK request retries remain part of the MAS treatment.",
        "process_isolation": "Each replicate runs in a fresh Python process. Baseline processes do not "
                             "load cognitive dependencies, and no in-memory state crosses replicates.",
        "bullwhip": "Not measured: the twin has no upstream purchase-order series. This is an explicit "
                    "study limitation; supplier deliveries are not used as a proxy for orders.",
    }
