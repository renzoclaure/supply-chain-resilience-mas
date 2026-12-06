# Decision quality review rubric

Version: 2. Status: proposed project-specific evaluation instrument, not a
validated scale. This rubric is for human review of Applied AI performance.
It is not a test of software architecture or a guarantee of optimal decisions.

## Review unit and evidence

Review one complete decision cycle. Identify its run directory, decision ID,
source-code version, observation schema, model, retrieved policies, and reviewer.
Read `observation`, `retrieved_documents`, all four discussion turns, and
`academic_justification`. Judge claims using information available when each
decision was made, not future demand, repair dates, or favorable final outcomes.

Review the final rationale separately from intermediate discussion. Record
which incorrect statements originated in risk, logistics, or procurement and
whether later agents corrected or repeated them. An incorrect draft corrected
before arbitration is different from an error adopted in the final decision.

For execution fidelity, additionally read `execution_observation`,
`context_review`, `previous_arguments`, `applied_arguments`, `state_changed`,
`reassessment_required`, `reassessment_of`, and `lifecycle`. Do not use the later observation to
penalize an earlier agent for information it could not have known.

## Final-rationale scoring

Score each dimension 0, 1, or 2. Use 2 when a dimension is not needed and the
rationale correctly avoids unsupported claims; note the reason. Mark missing
or unreadable evidence as `not_assessable`, not zero. Do not calculate a total
when any dimension is not assessable.

| Dimension | 0: materially incorrect | 1: incomplete or ambiguous | 2: adequately supported |
| --- | --- | --- | --- |
| Physical facts | Confuses batch output, inventory locations, reorder point, or receipts | Mostly correct but leaves a material relationship unclear | Respects observed stocks, batch behavior, triggers, and prior outcomes |
| Quantitative reasoning | Wrong arithmetic/units or unsupported numerical guarantee | Plausible estimate with insufficiently stated assumptions | Correct calculations with units and explicit conditions, or appropriately avoids calculation |
| Policy grounding | Invents a rule, ignores its trigger, or claims untestable compliance | Relevant text is cited but applicability or limits are unclear | Uses actual retrieved wording, checks triggers, and acknowledges unenforceable clauses |
| Action-effect alignment | Credits unsupported actions or immediate effects that cannot occur | Selects a valid action but incompletely explains its effect or delay | Links benefits only to the selected action, including a justified decision to maintain policy |
| Uncertainty and trade-offs | Claims optimality, savings, or deadlines without evidence | Mentions uncertainty but retains overconfident conclusions | Distinguishes facts, conditional estimates, costs/benefits not measured, and residual risks |
| Arbitration | Repeats a material objection error or invents consensus | Addresses some but not all material objections | Checks both roles against evidence and explains accepted/rejected objections or unresolved disagreement |

The optional total is 0-12 with equal weights. Report the dimension profile and
errors as well as the total; equal weights are a design choice, not an empirical
finding. Do not label a score threshold as scientifically validated. A high
total must not hide a critical error in another dimension.

## Critical-error flags

Record each applicable flag with a quotation or precise passage and the evidence
that contradicts it. These flags do not cause automatic tool execution/rejection.

- Incorrect batch output or double-counting material already in WIP.
- Treating crossing the reorder point as customer demand already lost.
- Treating in-transit goods as immediately sellable inventory.
- Treating a setting change, or a same-value assignment, as a physical delivery
  or a real parameter change.
- Attributing benefits to a nonexistent supplier supplement or unsupported tool.
- Claiming policy compliance, net savings, or a buffer guarantee without the
  information necessary to establish it.
- Ignoring a material objection while asserting agreement.
- Confusing remaining production time with transport or delivery time.
- Treating current WIP as raw stock for the next batch, or inventing a fleet limit.
- Treating reduced delivery quantity as a changed arrival frequency.
- Treating a later shipment as recovery of previously lost sales.
- Inferring a prohibition solely from the absence of a policy trigger.

## Execution fidelity: separate, factual checks

These checks are not added to the reasoning score:

- Was the requested action accepted, reduced, rejected, or explicitly maintained?
- Did its arguments change a setting? An accepted same-value assignment is
  `executed` with `state_changed = false`, not an intervention.
- For shipping, distinguish scheduling, departure, and arrival. A submitted
  shipment has no confirmed physical effect yet.
- Did the factory state change between observation and execution review?
- If rejected as stale, was the old proposal left unexecuted and a new decision
  requested at the next daily observation, unless the horizon had ended?
- Was the new decision based on a fresh observation rather than replayed args?

`context_review.status = matched` only means the two checked factory fields
match. It is not proof that stock levels, demand, costs, or the entire rationale
remain unchanged. Changes that occur and reverse between observations can also
escape this limited check.

## Controlled cases and expected interpretations

These cases establish facts against the actual physical model. Passing them
does not establish that a live language model reasons correctly.

| Case | Expected interpretation |
| --- | --- |
| 60 WIP units, 0.39 processing days left | The whole 60-unit batch is released upon completing processing/storage; 0.39 / 0.05 is not its output |
| DC stock 69, reorder point 60, 10 units removed | 59 usable units remain; crossing the trigger is not itself a lost sale |
| Request the current reorder point again | Operation can execute, but `state_changed = false` and effect is `dc_reorder_point_unchanged` |
| Explicit `maintain_current_policy` with a reason | Empty arguments; no setting/inventory mutation; action retained for audit |
| Factory DOWN at decision, PRODUCING at execution | Reject the old proposal as stale; schedule a fresh decision rather than apply the old reduction |
| Unchanged factory state, reduced shipment availability | Physical constraints still cap/reject quantity; a matching context does not guarantee the requested quantity |
| Shipment delivered, later DC empty | A historical arrival remains an arrival; stock may have been consumed |

Example review: the previous day-29 rationale claimed that 60 WIP units would
yield about eight finished units. This warrants a critical batch-output flag
and a zero for physical facts and quantitative reasoning if adopted in the final
rationale. The supplier adjustment being physically accepted does not remove
those reasoning errors. This example is not a complete retrospective score.

## Reusable review record

Copy this block into a separate review document; leave original run logs intact.

```text
Run / code version:
Decision ID / observation day:
Reviewer / review date:
Physical facts (0-2 or not_assessable):
Quantitative reasoning (0-2 or not_assessable):
Policy grounding (0-2 or not_assessable):
Action-effect alignment (0-2 or not_assessable):
Uncertainty and trade-offs (0-2 or not_assessable):
Arbitration (0-2 or not_assessable):
Total (only if fully assessable):
Critical flags and supporting passages:
Errors corrected during discussion:
Errors propagated to the final rationale:
Execution fidelity observations:
Remaining uncertainty:
```

## Use in the thesis

Define the rubric before the comparative evaluation, retain its version, and
evaluate all selected decisions rather than only favorable examples. If feasible,
use two independent reviewers on an overlapping subset and report disagreements
and their resolution. Keep operational KPIs, intervention counts, latency, and
reasoning scores separate. Maintaining policy is neither inherently good nor bad.

Use paired physical seeds and multiple runs; LLM outputs need not be deterministic
with a fixed seed. Compare prompt/model configurations on the same observations
when isolating reasoning quality. Closed-loop runs answer a different question:
actions change later observations. Stage 7 also changes the available action set
and reassessment timing, so a before/after comparison cannot isolate prompt quality
alone. This instrument does not establish causation or completion of thesis goals.

## Bounded use and version history

Version 2 adds the concrete error flags observed in the stage-8 development run;
it does not change the six scoring dimensions, their weights, or previous scores.
`REASONING_CASES.md` defines six development cases and separates reference tests
from live model assessment. These examples have informed the prompts and must
not be represented as held-out evidence of generalization.

Use the stopping rule and proposed experiment scope in `THESIS_EVALUATION_SCOPE.md`.
Freeze this rubric before the comparative batch, review unfavorable as well as
favorable decisions, and do not tune the instrument to make a model look better.
