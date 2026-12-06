"""Prepare the local policy index, then run the unchanged thesis simulator.

This process is launched by the web viewer. Indexing runs in a separate child
process so its embedding-model memory is released before the MAS starts.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys


PROJECT_ROOT = Path(__file__).resolve().parent


def run_job(seed: int, treatment: str, output_root: Path) -> int:
    """Return the simulator's exit code without hiding an incomplete run."""
    if treatment == "mas":
        print("Preparing and verifying the local contingency-policy index...", flush=True)
        index_command = [sys.executable, "-X", "utf8", "-u",
                         str(PROJECT_ROOT / "build_vector_db.py")]
        index_result = subprocess.run(index_command, cwd=PROJECT_ROOT, check=False)
        if index_result.returncode != 0:
            print("Policy-index preparation failed; simulation was not started.", flush=True)
            return index_result.returncode

    command = [sys.executable, "-X", "utf8", "-u", str(PROJECT_ROOT / "main.py"),
               "--seed", str(seed), "--treatment", treatment,
               "--output-root", str(output_root), "--no-show"]
    print(f"Starting the existing {treatment.upper()} simulator (seed {seed})...", flush=True)
    return subprocess.run(command, cwd=PROJECT_ROOT, check=False).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one isolated web demonstration.")
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--treatment", choices=("baseline", "mas"), required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    options = parser.parse_args()
    return run_job(options.seed, options.treatment, options.output_root)


if __name__ == "__main__":
    raise SystemExit(main())
