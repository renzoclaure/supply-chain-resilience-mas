# Paired experiment report

Batch status: complete

Complete runs: 22/22 attempted; 22 planned. Verified pairs: 10.

Differences below are MAS minus baseline. Extra MAS replicates are excluded from paired averages.

| Seed | Pair status | Fill-rate difference (pp) | Lost-unit difference | Partial cost difference (USD) | Recovery difference (days) |
| --- | --- | --- | --- | --- | --- |
| 100 | verified | 0.0000 | 0.0000 | 0.0000 | N/A |
| 101 | verified | 0.0000 | 0.0000 | 0.0000 | N/A |
| 102 | verified | 0.1949 | -1.0000 | 1900.0000 | 0.0000 |
| 103 | verified | 0.0000 | 0.0000 | 2000.0000 | N/A |
| 104 | verified | 0.0000 | 0.0000 | 2000.0000 | N/A |
| 105 | verified | 0.0000 | 0.0000 | 2000.0000 | 0.0000 |
| 106 | verified | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| 107 | verified | 0.0000 | 0.0000 | 0.0000 | N/A |
| 108 | verified | 0.0000 | 0.0000 | 0.0000 | 0.0000 |
| 109 | verified | 0.0000 | 0.0000 | 0.0000 | 0.0000 |

## Descriptive paired statistics

| Metric | Eligible pairs | Mean difference | Sample SD | Minimum | Maximum |
| --- | --- | --- | --- | --- | --- |
| fill_rate_percentage_points | 10 | 0.0195 | 0.0616 | 0.0000 | 0.1949 |
| lost_units | 10 | -0.1000 | 0.3162 | -1.0000 | 0.0000 |
| partial_cost_proxy_usd | 10 | 790.0000 | 1020.2941 | 0.0000 | 2000.0000 |
| recovery_days_recovered_pairs_only | 5 | 0.0000 | 0.0000 | 0.0000 | 0.0000 |

Recovery status counts (completed first replicates only):

- Baseline: {'no_observed_breach': 5, 'recovered': 5}
- MAS: {'no_observed_breach': 5, 'recovered': 5}

## Interpretation limits

Positive fill-rate differences favor MAS; negative lost-unit/cost/recovery differences favor MAS. Recovery differences use only pairs where both recovered: report censoring and possible selection bias. SD/range describe sample variation, not confidence intervals. No hypothesis test, causal attribution to RAG, total-cost claim or automatic reasoning score.

Costs exclude purchases, holding, normal transport, repairs, undefined SLA penalties and API charges. Bullwhip is not calculated because upstream order data are absent. Reasoning requires human review.

Recovery uses a predefined 5-day rolling unit fill rate of at least 95.0%, confirmed over 3 daily observations after an observed breach and repair. No-demand windows do not prove recovery. See AB_PROTOCOL.md.
