"""Plan or run bounded experiments through the SAME main.py entry point.

Default invocation only displays the plan. Paired execution requires --allow-api.
No physical entities are implemented here; failures stop the batch without retries.
"""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys

from .protocol import DEFAULT_SEEDS, make_plan, source_fingerprints
from .metrics import verify_pair
from .reporting import export_comparison, load_run, read_json, write_json


def run_one(seed, treatment, output_root):
    """Run one replicate in an isolated Python process and return its directory.

    Process isolation keeps the baseline free of cognitive dependencies and avoids
    native-library contamination between Matplotlib and PyTorch on Windows.
    """
    project_root = Path(__file__).resolve().parents[1]
    output_root = Path(output_root).resolve()
    command = [
        sys.executable, "-X", "utf8", "-u", "-B", str(project_root / "main.py"),
        "--seed", str(seed), "--treatment", treatment,
        "--output-root", str(output_root), "--no-show",
    ]
    subprocess.run(command, check=True, cwd=project_root)
    run_directories = list(output_root.glob(f"{treatment}_run_*"))
    if len(run_directories) != 1 or not run_directories[0].is_dir():
        raise RuntimeError("An isolated replicate did not produce exactly one run directory.")
    return run_directories[0]


def run_batch(seeds=DEFAULT_SEEDS, *, mode="baseline", extra_mas_repeats=2,
              output_root="outputs/experiments", allow_api=False):
    plan = make_plan(seeds, mode=mode, extra_mas_repeats=extra_mas_repeats)
    if mode == "paired" and not allow_api:
        raise ValueError("Paired execution can call the provider; explicitly pass --allow-api.")
    # One absolute batch root makes child-process results unambiguous on Windows.
    directory = (Path(output_root) / datetime.now(timezone.utc).strftime("ab_%Y%m%d_%H%M%S_%f")).resolve()
    directory.mkdir(parents=True, exist_ok=False)
    manifest = {"plan": plan, "source_sha256": source_fingerprints(), "status": "running",
                "runs": [{**item, "status": "not_started", "run_directory": None, "error_type": None}
                         for item in plan["runs"]]}
    manifest_path = directory / "experiment_manifest.json"
    write_json(manifest_path, manifest)
    first_replicates = {}
    try:
        for index, entry in enumerate(manifest["runs"], 1):
            attempt_root = directory / f"run_{index:03d}_{entry['treatment']}_seed_{entry['seed']}_rep_{entry['replicate']}"
            if source_fingerprints() != manifest["source_sha256"]:
                raise RuntimeError("Source files changed during the batch; do not mix experiment versions.")
            entry["status"] = "running"
            write_json(manifest_path, manifest)
            try:
                result_dir = Path(run_one(entry["seed"], entry["treatment"], attempt_root))
                entry["run_directory"] = str(result_dir.relative_to(directory))
                result = load_run(result_dir, plan["measurement"])
                if result["summary"]["seed"] != entry["seed"] or result["summary"].get("treatment") != entry["treatment"]:
                    raise ValueError("Returned run identity does not match the plan.")
                if source_fingerprints() != manifest["source_sha256"]:
                    raise RuntimeError("Source files changed while a run was executing.")
                if entry["replicate"] == 1:
                    pair = first_replicates.setdefault(entry["seed"], {})
                    pair[entry["treatment"]] = result
                    if "baseline" in pair and "mas" in pair:
                        verify_pair(pair["baseline"], pair["mas"])
                entry["status"] = "complete"
            except BaseException as error:
                entry["status"] = "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
                entry["error_type"] = type(error).__name__  # No provider payload or secrets.
                summaries = list(attempt_root.glob("*/run_summary.json"))
                if len(summaries) == 1:
                    entry["run_directory"] = str(summaries[0].parent.relative_to(directory))
                raise
            finally:
                write_json(manifest_path, manifest)
        manifest["status"] = "complete"
    except KeyboardInterrupt:
        manifest["status"] = "interrupted"
        raise
    except Exception as error:
        manifest.update(status="failed", error_type=type(error).__name__)
        print(f"Batch stopped: {type(error).__name__}. No remaining runs were launched.")
    finally:
        write_json(manifest_path, manifest)
        export_comparison(directory, manifest)
        print(f"Experiment reports: {directory.resolve()}")
    return directory


def parse_arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("plan", "baseline", "paired"), default="plan")
    parser.add_argument("--seeds", nargs="+", type=int, default=list(DEFAULT_SEEDS))
    parser.add_argument("--extra-mas-repeats", type=int, choices=(0, 1, 2), default=2,
                        help="Additional runs on the first seed; excluded from paired averages.")
    parser.add_argument("--output-root", default="outputs/experiments")
    parser.add_argument("--allow-api", action="store_true", help="Authorize provider calls for this paired batch.")
    return parser.parse_args(argv)


def main(argv=None):
    arguments = parse_arguments(argv)
    if arguments.mode == "plan":
        import json
        print(json.dumps(make_plan(arguments.seeds, extra_mas_repeats=arguments.extra_mas_repeats), indent=2))
        print("Plan only: no files written and no provider calls. Use --mode baseline for offline checks, "
              "or --mode paired --allow-api for the agreed live batch.")
        return 0
    if arguments.mode == "paired" and not arguments.allow_api:
        raise SystemExit("No calls made. Paired execution requires --allow-api.")
    directory = run_batch(arguments.seeds, mode=arguments.mode, extra_mas_repeats=arguments.extra_mas_repeats,
                          output_root=arguments.output_root, allow_api=arguments.allow_api)
    return 0 if read_json(directory / "experiment_manifest.json")["status"] == "complete" else 1


if __name__ == "__main__":
    raise SystemExit(main())
