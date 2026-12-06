# Auditable Multi-Agent Supply-Chain Resilience Prototype

Source code and frozen experimental evidence for a master's project in Applied
Artificial Intelligence by Renzo Claure, supervised by Professor Joao Carlos
Silva at the Polytechnic Institute of Cavado and Ave (IPCA).

The artifact connects a SimPy discrete-event simulation (DES) testbed to a
retrieval-augmented, LangGraph-orchestrated multi-agent workflow. The comparison
controller is the implemented deterministic distribution-centre $(s,S)$
replenishment rule. This is a research prototype based on synthetic parameters,
not a live industrial digital twin or an enterprise control system.

## Repository contents

| Path | Purpose |
| --- | --- |
| `digital_twin/` | SimPy entities, stochastic streams and telemetry. The package name is retained for code compatibility; the artifact is described academically as a DES testbed. |
| `ai_layer/` | LangGraph roles, structured decisions, policy retrieval and deterministic execution interface. |
| `experiments/` | Fixed paired A/B schedule, metrics, validation and comparison reporting. |
| `tests/` | Offline software tests using local doubles rather than hosted model calls. |
| `evidence/frozen_ab_batch/` | Completed 22-run experiment used in the project evaluation. |
| `evidence/cognitive_audit/` | Structured audit template and completed AI-assisted cognitive assessment with author-reviewed final determinations. |
| `docs/` | Technical A/B protocol, reasoning rubric and run-audit rules. |
| `main.py` | Entry point for one baseline or MAS simulation. |
| `web_demo_app.py` | Streamlit demonstration interface. |
| `WEB_DEMO_GUIDE.md` | Technical instructions for local use and private Streamlit deployment. |

The academic manuscript and presentation files are maintained separately from
this executable artifact.

## Evaluated experiment

The frozen batch uses protocol `paired-ab-v4-openai-isolated-io-retry`:

- 10 paired physical seeds: 100--109;
- one baseline and one primary MAS run per seed;
- two additional MAS repeats for Seed 100, reported separately;
- a fixed factory shutdown from simulated day 15 to day 25;
- separate operational and cognitive evidence streams.

Across the 10 primary pairs, MAS minus baseline produced:

| Measure | Observed paired result |
| --- | ---: |
| Mean unit fill-rate difference | +0.0195 percentage points |
| Mean lost-unit difference | -0.1 units |
| Mean partial-cost difference | +USD 790 per run |
| Recovery-time difference | 0 days across the 5 pairs with a service breach and confirmed recovery |

The primary cognitive audit covers 24 MAS decisions and has a mean score of
7.17/12. The two additional Seed 100 runs are preserved as supplementary
evidence and are not included in that primary mean. Execution fidelity is
reported separately from the six-dimensional reasoning score.

The audit workbook contains an initial AI-assisted assessment and the author's
final review of the principal discrepancies. It is not presented as independent
human inter-rater validation.

These are descriptive results for the tested synthetic configuration. They do
not establish statistical or population-level superiority.

## Version and provenance

The frozen experiment manifest records the original development revision
(`thesis-pre-ab-openai-v4`, commit `8a0441e`) together with SHA-256 values from
the executed checkout. These identifiers document the source state recorded at
experiment time; they are provenance fields from the development repository,
not navigable revisions of this public artifact repository. The public
`v1.0.0` release adds the Streamlit viewer and non-blocking reporting changes
without replacing the frozen evidence.

Each recorded run contains its physical seed, parameters, package versions and
source-file SHA-256 values. The authoritative batch manifest is:

`evidence/frozen_ab_batch/experiment_manifest.json`

## Environment setup

The evaluated environment used Python 3.10 and the pinned dependencies in
`requirements.txt`.

```powershell
conda create -n supply_chain_ai python=3.10
conda activate supply_chain_ai
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Add a valid `OPENAI_API_KEY` to the local `.env` file for MAS runs. Never commit
that file. Baseline runs do not call the hosted model.

Build the local ChromaDB policy index:

```powershell
python -X utf8 build_vector_db.py
```

The index is generated from `contingency_manual.txt` and is not stored in the
repository.

## Run one simulation

MAS treatment:

```powershell
python -X utf8 main.py --seed 42
```

Deterministic baseline:

```powershell
python -X utf8 main.py --seed 42 --treatment baseline
```

Run outputs are written under `outputs/`, which is ignored by Git. Inventory
plots are saved without opening a blocking window. Use `--show` only when an
interactive plot window is required.

## Run the Streamlit demonstration

```powershell
python -m streamlit run web_demo_app.py
```

The interface starts the same simulator in an isolated process and reads the
recorded output files. Demonstration runs are stored separately and do not alter
the frozen A/B dataset.

For deployment, configure `OPENAI_API_KEY` in the hosting platform's secret
manager. Do not place the key in the repository or ask visitors to provide it.
See `WEB_DEMO_GUIDE.md` for the source-only deployment workflow.

## Inspect or reproduce the paired protocol

Preview the fixed plan without writing outputs or calling OpenAI:

```powershell
python -X utf8 -m experiments.ab --mode plan
```

Run a new replication only after accepting the API cost:

```powershell
python -X utf8 -m experiments.ab --mode paired --allow-api
```

A new batch is a replication. It must not be silently pooled with or substituted
for the frozen dataset.

## Verification

The maintained tests do not call a hosted model:

```powershell
python -X utf8 -m unittest discover -s tests -v
```

Passing tests supports implementation correctness. It does not prove that an
agent's explanation is causally sound or operationally superior.

## Measurement boundaries

- Recovery is confirmed through a sustained five-day rolling service measure.
- The cost result is a partial proxy for lost units and expedited departures.
- Bullwhip is not measured because no upstream purchase-order series exists.
- The policy corpus contains three controlled directives rather than a live
  enterprise knowledge base.
- Generated actions pass deterministic schema, context and physical checks
  before they may affect the simulation.

## Security and excluded material

The repository must not contain `.env`, Streamlit secrets, API keys, local
virtual environments, generated ChromaDB files or personal working paths.
Academic drafts and study materials remain outside this repository.

## Licensing

No open-source licence has been selected. Until the author adds one, the source
is provided for examination and project reproducibility without granting general
reuse rights.
