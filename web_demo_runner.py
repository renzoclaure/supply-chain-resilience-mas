"""Single-run process manager and read-only evidence loader for the web demo.

The manager does not import SimPy or the agents. It runs the existing CLI and
reads only files belonging to its dedicated demonstration output directory.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Lock
from uuid import uuid4


@dataclass(frozen=True)
class RunSnapshot:
    session_dir: Path
    run_dir: Path | None
    status: str
    exit_code: int | None
    summary: dict | None
    decisions: list
    events: list
    activity: str


def read_json(path: Path):
    """Ignore a file that is absent or still being written by the simulator."""
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


class WebDemoRunner:
    """Permit one billable run at a time across all web sessions."""

    def __init__(self, project_root: Path):
        self.project_root = Path(project_root).resolve()
        self.output_root = self.project_root / "outputs" / "web_demo"
        self._lock = Lock()
        self._active_process = None
        self._active_session = None

    def is_running(self) -> bool:
        with self._lock:
            return self._active_process is not None and self._active_process.poll() is None

    def start(self, seed: int, treatment: str, *, api_key: str | None = None) -> Path:
        """Launch one isolated run; the credential stays in the child environment."""
        if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
            raise ValueError("Seed must be an integer from 0 to 4294967295.")
        if treatment not in ("baseline", "mas"):
            raise ValueError("Treatment must be baseline or mas.")
        if treatment == "mas" and not api_key:
            raise ValueError("An OpenAI API key is required for the MAS treatment.")

        with self._lock:
            if self._active_process is not None and self._active_process.poll() is None:
                raise RuntimeError("Another demonstration run is already in progress.")

            self.output_root.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            session_dir = self.output_root / f"session_{stamp}_{uuid4().hex[:8]}"
            session_dir.mkdir(exist_ok=False)
            environment = os.environ.copy()
            environment["PYTHONUNBUFFERED"] = "1"
            environment["PYTHONIOENCODING"] = "utf-8"
            environment["MPLBACKEND"] = "Agg"
            if treatment == "mas":
                environment["OPENAI_API_KEY"] = api_key
            else:
                environment.pop("OPENAI_API_KEY", None)
            command = [sys.executable, "-X", "utf8", "-u",
                       str(self.project_root / "web_demo_job.py"),
                       "--seed", str(seed), "--treatment", treatment,
                       "--output-root", str(session_dir)]
            try:
                with (session_dir / "activity.log").open("w", encoding="utf-8") as log:
                    process = subprocess.Popen(
                        command, cwd=self.project_root, env=environment,
                        stdout=log, stderr=subprocess.STDOUT,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
            except OSError:
                # Preserve the session directory as evidence of a startup failure.
                raise
            self._active_process = process
            self._active_session = session_dir
            return session_dir

    def sessions(self) -> list[Path]:
        """List only demonstration sessions; thesis experiment outputs stay hidden."""
        if not self.output_root.is_dir():
            return []
        return sorted((path for path in self.output_root.iterdir()
                       if path.is_dir() and path.name.startswith("session_")), reverse=True)

    def snapshot(self, session_dir: Path) -> RunSnapshot:
        """Read the most recent audit, decisions and completed physical trace."""
        session_dir = Path(session_dir).resolve()
        if session_dir.parent != self.output_root.resolve() or not session_dir.is_dir():
            raise ValueError("The selected session is outside the web demonstration.")

        with self._lock:
            process = self._active_process if session_dir == self._active_session else None
            exit_code = process.poll() if process is not None else None
            running = process is not None and exit_code is None

        summaries = sorted(session_dir.glob("*/run_summary.json"))
        run_dir = summaries[0].parent if summaries else None
        summary = read_json(summaries[0]) if summaries else None
        decisions = read_json(run_dir / "ai_decisions_log.json") if run_dir else None
        if not isinstance(decisions, list):
            decisions = []
        complete = (isinstance(summary, dict) and summary.get("status") == "complete"
                    and exit_code in (None, 0))
        events = read_json(run_dir / "simulation_events.json") if complete else None
        if not isinstance(events, list):
            events = []
        if running:
            status = "running"
        elif complete:
            status = "complete"
        elif ((summary and summary.get("status") == "failed")
              or exit_code not in (None, 0)):
            status = "failed"
        else:
            status = "interrupted"

        log_path = session_dir / "activity.log"
        try:
            with log_path.open("r", encoding="utf-8", errors="replace") as log:
                activity = "".join(deque(log, maxlen=100))
        except OSError:
            activity = ""
        return RunSnapshot(session_dir, run_dir, status, exit_code,
                           summary if isinstance(summary, dict) else None,
                           decisions, events, activity)
