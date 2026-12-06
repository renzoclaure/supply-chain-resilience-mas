# Paired A/B protocol and execution guide

Version: paired-ab-v4-openai-isolated-io-retry. Status: implemented for a bounded, exploratory evaluation.
No live MAS batch has been run as part of implementation. The values below must
be frozen before collecting the main comparison; do not tune them to make MAS win.

## Research contrast and architecture

The contrast is the incremental effect of adding the current MAS to the existing
heuristic-controlled simulated supply chain. It does not isolate RAG, negotiation
or model choice, and it does not represent every commercial ERP system.

| Layer | Responsibility |
| --- | --- |
| `digital_twin/models.py` | Original supplier, factory, DC, customer and disruption processes, unchanged |
| `main.py` | One shared physical composition/event loop for baseline and MAS; default remains MAS |
| `ai_layer/` | Existing reasoning, RAG and audited tool interface; baseline uses the interface but never initializes the agent/model/RAG clients |
| `run_audit.py` | Status, timing and completion evidence, unchanged by this stage |
| `experiments/protocol.py` | Prespecified schedule, measurement settings and source fingerprints |
| `experiments/metrics.py` | Measurements from completed physical events, no physical simulation |
| `experiments/reporting.py` | Pair validation results, descriptive statistics and blank review template |
| `experiments/ab.py` | Sequential coordination through the same `main()` entry point |

The superseded `experiment_runner.py` was archived and removed from the active
tree. The historical archive is not an executable project component.

## Treatments

**Baseline:** unchanged supplier lots and the original automatic DC (s,S)
replenishment. It checks inventory position against s, requires at least 10
factory finished units, requests replenishment toward S and applies existing
stock, truck and reserved-space constraints. Its process timing is exactly the
one in `DistributionCenter.manage_replenishment`, including waiting for the
normal shipment and the subsequent half-day pause. No additional recovery agent,
extra waiting penalty or weakened physical policy is introduced.

**MAS:** that same network and automatic replenishment, with OpenAI `gpt-5-mini`,
retrieved policies, tools, daily calendar observations, and 0.5-day actuation
delay for each decision. The delay is assumed, not measured organizational time.
Baseline has no additional managerial intervention to delay. This is an explicit
treatment asymmetry: compare combined controller performance, not pure reasoning
speed. Sensitivity to that assumption is not tested in this version.

Both retain the configured 50-day horizon, failure at day 15, repair after 10
days, initial inventories, customer demand and supplier arrival distributions.
The breakdown is fixed; demand and supplier arrivals are stochastic. Neither
controller can shorten repair. Fixed seeds do not make LLM responses deterministic.

## Prespecified measurements

### Service and first confirmed recovery

Full-run unit fill rate = 100 x fulfilled units / demanded units. Demand equals
fulfilled plus lost units; partial fulfilment is included. No demand yields null.

For recovery, at each integer day d from day 20 through 50, calculate unit fill
rate over the full window [d-5, d). The first window begins at the disruption day.
The target is 95%. Record the first window below this target as an observed breach.
Then require three consecutive daily windows at or above target, each with positive
demand and evaluated at or after repair. The third qualifying observation is the
confirmation day. Time to recovery = confirmation day minus disruption day.
Do not backdate confirmation to the first qualifying day.

These overlapping windows are not independent samples. Five days, 95%, and three
observations are pragmatic operational choices, not calibrated or universally
validated constants. This definition measures service recovery, not repair time,
first stock arrival, or an SLA target. Old recovery metrics using different
definitions must not be directly compared with this one.

Four statuses remain distinct:

- `recovered`: the confirmation rule was met; report duration.
- `not_recovered_by_horizon`: a breach occurred but recovery was not confirmed;
  duration is null and the available follow-up is reported, not fabricated zero.
- `no_observed_breach`: positive-demand windows exist but none breached 95%;
  no recovery duration is assigned. This does not mean there were no lost sales.
- `not_assessable`: no positive-demand full windows were available.

A later breach after first confirmation is flagged separately; initial sustained
recovery is not a guarantee of permanent stability. Paired recovery differences
are calculated only when BOTH runs recovered. Report the eligible pair count and
all recovery-status counts alongside those differences: selection of recovered
pairs can bias the average. This package does not implement survival inference.

### Partial economic proxy, not total cost

Assuming the configured currency is USD:

`partial_cost_proxy_usd = lost_units * COST_PER_LOST_SALE + expedited_departures * EXPEDITE_SHIPPING_COST`

Each actual expedited departure is charged once, including a physically reduced
load. Scheduling, rejection and arrival are not additional charges. Normal-speed
shipments requested through the emergency tool are not expedited shipments.

This excludes supplier purchases, holding, normal transport, repairs, API costs
and undefined SLA penalties. In particular, larger supplier lots can have costs
this proxy does not capture. Never label it total cost, net savings or optimal
economic performance. `SLA_MAX_DAYS` and `PENALTY_COST` exist but do not by themselves
define a defensible penalty trigger in this lost-sales model.

### Bullwhip and cognitive quality

Bullwhip remains null with `not_measurable_without_upstream_order_series`.
Supplier delivery variance is not relabeled as order amplification. The proposal's
bullwhip commitment is explicitly scoped as a study limitation because this twin
does not represent upstream purchase orders. It is not silently removed or declared
achieved, and supplier deliveries are not used as a substitute. If bullwhip
measurement is required as a mandatory result, that would require a new physical-model
extension and a new protocol version before the main experiment begins.

Thesis wording:

> The bullwhip effect was not calculated because the implemented digital twin does
> not explicitly represent upstream purchase orders. Supplier deliveries were not
> treated as equivalent to orders. This is reported as a limitation of the current
> prototype and as an opportunity for future model extension.

Decision quality is reviewed using `DECISION_QUALITY_RUBRIC.md` and
`REASONING_CASES.md`. A blank review record is generated for every available MAS
decision, including rejected and partial-run decisions. No automatic score is
inferred from tool acceptance or successful JSON. Review all selected decisions,
preserving errors and their propagation through arbitration.

## Pairing, schedule and failure policy

Default main schedule: seeds 100-109, one baseline and one MAS run per seed.
Alternate treatment order by seed index. Add two MAS repeats on the first seed
(100), giving 22 runs total; these repeats are reported separately and never
counted as extra independent pairs. Confirm seed exposure before calling this a
held-out evaluation. Seed 42 is a development/smoke seed, not held-out evidence.

For each complete pair, require identical seed, horizon, physical parameters,
random-stream version, recorded code hashes and package versions. Compare the
exact customer demand times AND quantities and each supplier's arrival times.
Supplier quantities may differ because they are an intervention, not a shared
exogenous input. Input mismatches stop the batch; no valid-pair claim is made.

The manifest stores the entire schedule and source fingerprints before launching
any run. Check fingerprints before and after each run. No source editing during
a batch. Model backend drift cannot be ruled out merely by matching requested
model names; disclose this limitation of hosted models.

Stop on the first failed run or invalid pair, retaining failed and unstarted
entries. No automatic replacement, semantic repair or resume is implemented.
Do not keep rerunning until results improve. A subsequent attempt requires an
explicit decision and a new directory; retain and report previous attempts.
Never combine unfinished-run KPIs with full-horizon outcomes. Filesystem failures
may prevent an updated report; a missing final status is not completion.

Report paired MAS-minus-baseline differences, per-seed results, n, median, mean,
sample SD and range. Positive fill-rate differences favor MAS; negative lost-unit,
partial-cost and recovered-pair time differences favor MAS. These are descriptive
statistics, not confidence intervals or a significance test. Ten pairs are a
resource-bounded exploratory sample, not a power calculation. Do not increase
sample size after seeing results merely to obtain significance.

Runs are sequential in one process; model/index initialization may be cached
after the first MAS run. Wall times include startup, exports and deliberate
pauses, so do not interpret them as pure inference speed or virtual recovery time.

Batch figures are saved with a non-GUI canvas, without waiting for plot windows
to close. Single runs retain interactive display; add `--no-show` to save without
opening a window. This export option does not change physical events or decisions.

## Execution in PowerShell

Use the existing `supply_chain_ai` environment. UTF-8 is explicit because inherited
Windows pipe encodings can fail when the original simulator prints symbols.

```powershell
conda activate supply_chain_ai
```

Activate the environment instead of invoking its Python executable by absolute
path from an unactivated shell. In implementation checks, direct invocation
terminated during native Matplotlib rendering, while `conda run -n supply_chain_ai`
completed the same rendering and full baseline export. No package installation or
physical-model workaround was required.

1. Preview the default plan without writing files or calling the provider:

```powershell
python -X utf8 -m experiments.ab --mode plan
```

2. Optional offline verification on the development seed (already performed during
   implementation; repeating it is not a requirement):

```powershell
python -X utf8 -m experiments.ab --mode baseline --seeds 42
```

3. Once scope and the provider-call budget are accepted, launch the fixed main batch:

```powershell
python -X utf8 -m experiments.ab --mode paired --allow-api
```

This third command actually contacts OpenAI. It requires the existing API setup and
prepared Chroma index. No index rebuild is required for this stage. The default
plan has 12 MAS runs; successful cycles make five logical model calls each, with
possible provider retries. Total cycle count, runtime and token usage are not
guaranteed in advance. Running without `--allow-api` refuses paired execution.

The provider was changed before the main batch because the previous Groq free-tier
limit of 8,000 tokens per minute had already rejected a single request. OpenAI
`gpt-5-mini` uses `reasoning_effort="low"`, no custom temperature and two eligible
SDK retries. This is a new protocol version: never pool its outputs with earlier
Groq development runs. Hosted-model behavior is not guaranteed deterministic.
Provider capabilities and limits were checked on the official
[OpenAI GPT-5 mini model page](https://developers.openai.com/api/docs/models/gpt-5-mini)
and [Groq rate-limit reference](https://console.groq.com/docs/rate-limits) on
2026-09-14; future replications must recheck them.

Every replicate runs in a fresh Python child process. This preserves the intended
baseline boundary: a baseline process never imports the model, embeddings or
vector database, and no Python globals or native-library state pass from one
replicate to another. The isolation also prevents a verified Windows conflict in
which loading Matplotlib before PyTorch caused `shm.dll` to fail with `WinError 127`.
This execution correction changes no physical parameter, prompt, policy, decision
rule, seed, metric or run order. The two stopped pre-isolation batches are retained
as infrastructure failures and are not part of the valid comparison.

Experiment summaries and manifests are published through a temporary JSON document
and atomic replacement. On Windows, replacement now retries only `PermissionError`
six times with bounded exponential delays (1.55 seconds maximum configured waiting
if all five waits occur). Persistent failure still stops the batch and remains
visible. These wall-clock waits do not advance SimPy time or repeat model calls.
The change responds to a transient file lock observed after three verified pairs;
that stopped batch is retained but excluded from the final `v4` comparison.

The original single-run commands also work:

```powershell
python -X utf8 main.py --seed 42
python -X utf8 main.py --seed 42 --treatment baseline
```

Each batch gets a new directory under `outputs/experiments` containing:

- `experiment_manifest.json`: plan, code identity, every run's status and location.
- `comparison.md`: readable per-seed and descriptive comparison.
- `comparison.json`: numerical outcomes, rolling service windows and validation.
- `decision_review_template.json`: unscored structured-review records; never overwrite
  your completed review with generated scores.
- One separate output directory per attempted run, retaining its summary,
  metadata, decisions, original reports and new `simulation_events.json`.

Keep all four summary files and underlying run evidence. A baseline-only check
has zero verified pairs and is not an A/B result.

## Implementation verification (2026-09-14)

The maintained offline suite passed 129 tests. The real development baseline on
seed 42 completed all 50 simulated days and exported the PNG, original reports,
event trace, run summary and comparison files. Observed demand was 489 units,
fulfilled demand 449, lost demand 40, and full-run fill rate 91.8200%. The partial
cost proxy was USD 4,000 with no expedited departure. The predefined recovery
rule confirmed recovery on day 37, or 22 days after disruption; this is not the
10-day repair duration and must not be compared to older recovery definitions.

Evidence directory:
`outputs/verification_stage11/ab_20260914_182808_087304/`.
Earlier development export/encoding failures remain in separate directories and
are not relabeled complete or included in the main comparison. A stale `running`
status after process termination is unconfirmed, not successful. No live model
call, main seed-100-109 run, or A/B superiority claim is part of this verification.
