"""Record experiment completion and timing without controlling the simulation.

This observer never chooses actions, retries models, or advances SimPy time.
A completed cognitive call is not proof of a correct or executed decision.
"""

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from time import perf_counter

from io_utils import atomic_write_json


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _error_details(error, stage):
    # Provider exception messages may echo requests or credentials. Save only
    # type and numeric HTTP status; do not serialize message/body/headers.
    status = getattr(error, "status_code", None)
    return {"type": type(error).__name__, "stage": stage,
            "http_status": status if type(status) is int else None}


class RunAudit:
    """One run's status file; normal completion requires the full horizon."""

    def __init__(self, output_dir, seed, horizon_days):
        self.path = Path(output_dir) / "run_summary.json"
        self.env = None
        self.stage = "startup"
        self._metrics = None
        self._started = None
        dependencies = {}
        for package in ("simpy", "langgraph", "langchain-openai", "openai", "pydantic",
                        "langchain-core", "langchain-chroma", "chromadb", "langchain-huggingface"):
            try:
                dependencies[package] = version(package)
            except PackageNotFoundError:
                dependencies[package] = None
        self.data = {
            "schema_version": "run-summary-v1", "seed": seed,
            "requested_horizon_days": horizon_days, "simulated_until_day": None,
            "status": "running", "started_at_utc": None, "finished_at_utc": None,
            "wall_time_seconds": None, "error": None, "metrics": None,
            "cognitive_configuration": None, "dependency_versions": dependencies,
            "cognitive_cycles": [],
            "timing_scope": "Run wall time includes initialization, simulation, cognitive calls and exports; "
                            "cycle wall time includes retrieval, provider retries and deliberate pauses. "
                            "Neither is simulated time or pure model-inference latency.",
        }

    def __enter__(self):
        self._started = perf_counter()
        self.data["started_at_utc"] = _utc_now()
        self._save()
        return self

    def checkpoint(self, stage):
        self.stage = stage
        self._save()

    def set_metrics(self, *, service, factory):
        # Keep results private until the entire run, including exports, succeeds.
        self._metrics = {"service": deepcopy(service), "factory": deepcopy(factory)}

    @contextmanager
    def cognitive_cycle(self, observation_day):
        previous_stage = self.stage
        self.stage = "cognitive_cycle"
        record = {"cycle_index": len(self.data["cognitive_cycles"]) + 1,
                  "observation_day": observation_day, "decision_id": None,
                  "status": "running", "wall_time_seconds": None, "error": None}
        self.data["cognitive_cycles"].append(record)
        self._save()
        started = perf_counter()
        try:
            yield record
        except BaseException as error:
            record["status"] = "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
            record["error"] = _error_details(error, self.stage)
            raise  # No fallback, retry, or swallowed model failure.
        else:
            record["status"] = "complete"
            self.stage = previous_stage
        finally:
            record["wall_time_seconds"] = round(perf_counter() - started, 6)
            self._save()

    def __exit__(self, error_type, error, traceback):
        incomplete = error is None and (
            self.env is None or self.env.now != self.data["requested_horizon_days"] or self._metrics is None
        )
        if incomplete:
            error = RuntimeError("Run did not reach its exact horizon with final metrics.")
        self.data["finished_at_utc"] = _utc_now()
        if error is None:
            self.data.update(status="complete", metrics=self._metrics)
            self.stage = "complete"
        else:
            status = "interrupted" if isinstance(error, KeyboardInterrupt) else "failed"
            self.data.update(status=status, error=_error_details(error, self.stage), metrics=None)
        self._save()
        if incomplete:
            raise error
        return False  # Preserve the original exception for the caller.

    def _save(self):
        self.data["stage"] = self.stage
        self.data["simulated_until_day"] = self.env.now if self.env is not None else None
        self.data["wall_time_seconds"] = round(perf_counter() - self._started, 6)
        # Replace only this run's summary, after writing a complete JSON document.
        # A hard process kill may leave 'running'; never interpret that as complete.
        atomic_write_json(self.path, self.data)
