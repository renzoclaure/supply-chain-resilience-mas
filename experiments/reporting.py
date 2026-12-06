"""Transparent paired summaries and blank human review records; no AI grader."""

from collections import Counter
import json
from pathlib import Path
from statistics import mean, median, stdev

from io_utils import atomic_write_json

from .metrics import calculate_outcomes, paired_differences, verify_pair


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    atomic_write_json(path, value)


def load_run(directory, measurement):
    directory = Path(directory)
    result = {"summary": read_json(directory / "run_summary.json"),
              "metadata": read_json(directory / "run_metadata.json"),
              "events": read_json(directory / "simulation_events.json")}
    if result["summary"]["status"] != "complete":
        raise ValueError("Incomplete runs cannot supply full-horizon outcomes.")
    result["outcomes"] = calculate_outcomes(result["events"], result["metadata"]["parameters"], measurement)
    if result["outcomes"]["service"] != result["summary"]["metrics"]["service"]:
        raise ValueError("Event-derived service does not match the run summary.")
    return result


def describe(values):
    values = [value for value in values if value is not None]
    return {"n": len(values), "mean": mean(values) if values else None,
            "median": median(values) if values else None,
            "min": min(values) if values else None, "max": max(values) if values else None,
            "sample_sd": stdev(values) if len(values) > 1 else None}


def export_comparison(batch_dir, manifest):
    """Analyze completed pairs; retain failures, repeats and excluded pairs visibly."""
    batch_dir = Path(batch_dir)
    runs, review = {}, []
    for entry in manifest["runs"]:
        if not entry.get("run_directory"):
            continue
        directory = batch_dir / entry["run_directory"]
        if entry["status"] == "complete":
            runs[(entry["seed"], entry["treatment"], entry["replicate"])] = load_run(
                directory, manifest["plan"]["measurement"])
        decisions_path = directory / "ai_decisions_log.json"
        if entry["treatment"] == "mas" and decisions_path.exists():
            for decision in read_json(decisions_path):
                review.append({"run_directory": entry["run_directory"], "run_status": entry["status"],
                               "decision_id": decision["decision_id"], "day": decision["day"],
                               "execution_status": decision["status"], "reviewer": None,
                               "scores": dict.fromkeys(("physical_facts", "quantitative_reasoning", "policy_grounding",
                                                        "action_effect_alignment", "uncertainty", "arbitration")),
                               "critical_flags_and_evidence": [], "review_status": "not_reviewed"})
    pairs = []
    for seed in manifest["plan"]["seeds"]:
        baseline, mas = runs.get((seed, "baseline", 1)), runs.get((seed, "mas", 1))
        pair = {"seed": seed, "status": "incomplete_pair", "differences_mas_minus_baseline": None}
        if baseline and mas:
            try:
                verify_pair(baseline, mas)
            except ValueError as error:
                pair.update(status="invalid_pair", reason=str(error))
            else:
                pair.update(status="verified", differences_mas_minus_baseline=paired_differences(
                    baseline["outcomes"], mas["outcomes"]),
                    recovery_status={"baseline": baseline["outcomes"]["recovery"]["status"],
                                     "mas": mas["outcomes"]["recovery"]["status"]})
        pairs.append(pair)
    verified = [pair for pair in pairs if pair["status"] == "verified"]
    metric_names = ("fill_rate_percentage_points", "lost_units", "partial_cost_proxy_usd", "recovery_days_recovered_pairs_only")
    summaries = {name: describe([pair["differences_mas_minus_baseline"][name] for pair in verified]) for name in metric_names}
    recovery_counts = {treatment: dict(Counter(
        run["outcomes"]["recovery"]["status"] for (seed, label, replicate), run in runs.items()
        if label == treatment and replicate == 1)) for treatment in ("baseline", "mas")}
    complete = sum(entry["status"] == "complete" for entry in manifest["runs"])
    attempted = sum(entry["status"] != "not_started" for entry in manifest["runs"])
    report = {"protocol_version": manifest["plan"]["protocol_version"], "batch_status": manifest["status"],
              "planned_runs": len(manifest["runs"]), "attempted_runs": attempted, "complete_runs": complete,
              "completion_rate_of_attempts_pct": 100 * complete / attempted if attempted else None,
              "verified_pairs": len(verified), "pairs": pairs, "paired_descriptive_statistics": summaries,
              "recovery_status_counts_first_replicates": recovery_counts,
              "runs": [{"seed": seed, "treatment": treatment, "replicate": replicate,
                        "wall_time_seconds": run["summary"]["wall_time_seconds"], "outcomes": run["outcomes"]}
                       for (seed, treatment, replicate), run in runs.items()],
              "interpretation": "Positive fill-rate differences favor MAS; negative lost-unit/cost/recovery differences "
                                "favor MAS. Recovery differences use only pairs where both recovered: report censoring "
                                "and possible selection bias. SD/range describe sample variation, not confidence intervals. "
                                "No hypothesis test, causal attribution to RAG, total-cost claim or automatic reasoning score."}
    write_json(batch_dir / "comparison.json", report)
    # Never overwrite completed human review work if analysis is invoked again.
    review_path = batch_dir / "decision_review_template.json"
    if not review_path.exists():
        write_json(review_path, review)
    lines = ["# Paired experiment report", "", f"Batch status: {manifest['status']}", "",
             f"Complete runs: {complete}/{attempted} attempted; {len(manifest['runs'])} planned. Verified pairs: {len(verified)}.", "",
             "Differences below are MAS minus baseline. Extra MAS replicates are excluded from paired averages.", "",
             "| Seed | Pair status | Fill-rate difference (pp) | Lost-unit difference | Partial cost difference (USD) | Recovery difference (days) |",
             "| --- | --- | --- | --- | --- | --- |"]
    for pair in pairs:
        values = pair["differences_mas_minus_baseline"] or {}
        cells = ["N/A" if values.get(key) is None else f"{values[key]:.4f}" for key in metric_names]
        lines.append(f"| {pair['seed']} | {pair['status']} | " + " | ".join(cells) + " |")
    lines += ["", "## Descriptive paired statistics", "",
              "| Metric | Eligible pairs | Mean difference | Sample SD | Minimum | Maximum |",
              "| --- | --- | --- | --- | --- | --- |"]
    for name, summary in summaries.items():
        cells = ["N/A" if summary[key] is None else f"{summary[key]:.4f}" for key in ("mean", "sample_sd", "min", "max")]
        lines.append(f"| {name} | {summary['n']} | " + " | ".join(cells) + " |")
    lines += ["", "Recovery status counts (completed first replicates only):", "",
              f"- Baseline: {recovery_counts['baseline']}", f"- MAS: {recovery_counts['mas']}"]
    measurement = manifest["plan"]["measurement"]
    lines += ["", "## Interpretation limits", "", report["interpretation"], "",
              "Costs exclude purchases, holding, normal transport, repairs, undefined SLA penalties and API charges. "
              "Bullwhip is not calculated because upstream order data are absent. Reasoning requires human review.", "",
              f"Recovery uses a predefined {measurement['rolling_window_days']}-day rolling unit fill rate of at least "
              f"{measurement['service_target_pct']}%, confirmed over {measurement['sustained_observations']} daily observations "
              "after an observed breach and repair. No-demand windows do not prove recovery. See AB_PROTOCOL.md.", ""]
    (batch_dir / "comparison.md").write_text("\n".join(lines), encoding="utf-8")
    return report
