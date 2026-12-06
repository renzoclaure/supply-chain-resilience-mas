# Run completion and timing evidence

Version: 1. Each new `main.py` run writes `run_summary.json` in its own output
directory. This complements, rather than replaces, `run_metadata.json`, the
decision log and physical reports. Existing outputs are never backfilled.

## Why this is the last pre-evaluation correction

A directory containing a decision log is not proof of a complete simulation.
Provider initialization, a later model call, an interruption, or an export can
fail after a folder is created. Comparing such partial results with complete
runs would threaten the A/B evaluation. This correction makes the distinction
explicit without attempting to improve the model's answers.

`run_audit.py` is a small lifecycle observer. It neither implements physical
entities nor chooses/retries actions. `main()` creates the run directory and
enters the observer; `_run_simulation()` retains the existing setup and event
loop in their original order. The original twin remains in `digital_twin/models.py`.

## Reading the summary

| Field | Interpretation |
| --- | --- |
| `status = running` | No confirmed final outcome. The process may still be active or may have been killed abruptly. Never count as complete. |
| `status = complete` | The exact requested horizon was reached, existing exports returned successfully, and final service/factory metrics were supplied. This does not mean the MAS made correct decisions. |
| `status = failed` | An observed exception or incomplete normal return prevented completion. |
| `status = interrupted` | A caught `KeyboardInterrupt` (normally Ctrl+C) interrupted the run. |
| `simulated_until_day` | Actual environment time when the summary was saved; null if no environment was created. |
| `error` | Exception class, stage and numeric HTTP status if present. Provider message, body, request and headers are intentionally excluded. |
| `metrics` | Existing service and factory-time metrics, published only for complete runs. Null for unsuccessful runs, never fabricated zeros. |
| `cognitive_cycles` | Each attempted graph cycle, observation day, return/failure/interruption, elapsed wall time, and decision ID once a proposal was recorded. |
| `cognitive_configuration` | Allowlisted requested model names, temperatures, SDK retry settings, fixed protocol, configured pauses and RAG configuration; null if startup failed before capture. |
| `dependency_versions` | Installed versions of the listed relevant packages; null means package metadata was unavailable. This is not a full environment lockfile. |

A cognitive cycle marked `complete` means the graph returned; the corresponding
decision can still be rejected or reduced by execution-time checks. Read
`ai_decisions_log.json` for the physical outcome. Partial intermediate graph
messages from a failed call are not captured by this observer; no explanatory
text or substitute decision is invented. Model names are requested settings,
not proof of the provider's immutable backend revision.

## Time domains

- `wall_time_seconds`: elapsed real time inside the audit context, including
  startup imports/model and index initialization, physical computation, cognitive
  cycles and exports. Directory creation and dependency-version discovery precede
  the context. Audit I/O has small overhead; this is not pure inference latency.
- Each cycle's wall duration includes RAG retrieval, model calls, SDK retries and
  the existing deliberate pauses. No per-request token usage, billed cost or
  isolated provider latency is measured here.
- `configured_pause_seconds_per_successful_cycle = 9`: three 3-second pauses in
  the unchanged protocol. This is configuration, not measured sleep duration.
  Failed cycles may not reach all three pauses; do not subtract nine seconds
  from every attempt and call the result inference time.
- SimPy days and the assumed 0.5-day actuation delay are separate from wall time.
  The observer does not advance, reset or otherwise alter that clock.

## Storage and failure limits

Updates write a temporary JSON file in the run directory and then replace only
that run's summary. A hard kill or power loss cannot be guaranteed to produce a
final status. A storage/permission failure may prevent updates; an absent or
still-running summary is not a successful run. These files are mutable audit
evidence, not signed or tamper-proof records. Exceptions still propagate to the
caller; no recovery loop or default `maintain_current_policy` is introduced.

All unsuccessful attempts must be counted when reporting experiment completion
rate. Exclude them from full-horizon KPI comparisons, but disclose the resulting
missing data and possible completion bias. Do not silently rerun until success.

This stage does not define recovery-time, monetary impact or bullwhip metrics.
Those remain explicit scope/measurement decisions for the A/B package. It does
not fix or conceal residual reasoning errors. At that stage, the Groq provider,
model, prompts, policies, physical settings, action set and decision cadence
remained unchanged.

## Commands

```powershell
python -B -m unittest discover -s tests -p "test_digital_twin_*.py" -q
python main.py --seed 42
```

The tests use local doubles for external services. File-writing tests use
isolated temporary directories under `tests`, verify their parent, and clean
them up. No real provider request or Chroma rebuild is needed for verification.
