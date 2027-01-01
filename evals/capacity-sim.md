Synthetic service times: not evidence that a target is met

# Capacity simulation of the pipeline's clock

Written by `python -m app.evals.capacity_sim_report` from `evals/capacity/synthetic.yaml`; do not edit.
Every figure is modelled, from 100 seeded runs per case. Lane quotas are scenarios, not known AWS limits.
It has not been checked against a timed run, so no figure here sizes a limiter, a pool or a quota request.

## Scenario: lane 1 at 5M (lane 1 5,000,000, lane 2 20,000,000 weighted tokens a minute)

### B9 latency gates (modelled)

| Case | Gate | Modelled P95 | Verdict |
|---|---|---|---|
| 1,000 pages | Pages visible, P95 at or under 90 s | 26 s | inside |
| 1,000 pages | All pages checked, P95 under 300 s | 525 s | outside |
| 4,000 pages | Pages visible, P95 at or under 90 s | 78 s | inside |
| 4,000 pages | All pages checked, P95 under 300 s | 990 s | outside |
| 5 bundles of 4,000 pages | All pages checked, P95 under 300 s | 3494 s | outside |

### The bundle's clock (seconds)

| Case | Complete P50 | P90 | P95 | P99 | First page P95 | First page checked P95 | Pages unfinished at 300 s (mean) | Model cost per 1,000 pages | Complete P95 if the limiter holds `max_tokens` |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 371 | 448 | 525 | 568 | 13 | 81 | 26.8 | US$8.47 | 620 |
| 4,000 pages | 884 | 969 | 990 | 1019 | 28 | 96 | 2957.4 | US$8.39 | 1595 |
| 5 bundles of 4,000 pages | 3382 | 3450 | 3494 | 3578 | 28 | 101 | 18905.8 | US$8.45 | 6587 |

### The lanes

| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) | Throttles (mean) | Retries (mean) |
|---|---|---|---|---|---|---|
| 1,000 pages | lane1 | 15 / 70 | 223 | 2,593,500 | 37 | 5.7 |
| 1,000 pages | lane2 | 0 / 0 | 51 | 796,200 | 0 | 2.6 |
| 4,000 pages | lane1 | 247 / 468 | 623 | 2,652,000 | 219 | 23.2 |
| 4,000 pages | lane2 | 0 / 0 | 104 | 1,270,700 | 0 | 10.2 |
| 5 bundles of 4,000 pages | lane1 | 1445 / 2722 | 958 | 3,125,500 | 1323 | 116.4 |
| 5 bundles of 4,000 pages | lane2 | 0 / 0 | 154 | 1,969,700 | 0 | 59.1 |

## Scenario: lane 1 at 10M (lane 1 10,000,000, lane 2 20,000,000 weighted tokens a minute)

### B9 latency gates (modelled)

| Case | Gate | Modelled P95 | Verdict |
|---|---|---|---|
| 1,000 pages | Pages visible, P95 at or under 90 s | 26 s | inside |
| 1,000 pages | All pages checked, P95 under 300 s | 426 s | outside |
| 4,000 pages | Pages visible, P95 at or under 90 s | 78 s | inside |
| 4,000 pages | All pages checked, P95 under 300 s | 695 s | outside |
| 5 bundles of 4,000 pages | All pages checked, P95 under 300 s | 1917 s | outside |

### The bundle's clock (seconds)

| Case | Complete P50 | P90 | P95 | P99 | First page P95 | First page checked P95 | Pages unfinished at 300 s (mean) | Model cost per 1,000 pages | Complete P95 if the limiter holds `max_tokens` |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 324 | 415 | 426 | 497 | 13 | 81 | 3.4 | US$8.45 | 481 |
| 4,000 pages | 604 | 685 | 695 | 729 | 28 | 96 | 1955.4 | US$8.38 | 989 |
| 5 bundles of 4,000 pages | 1782 | 1877 | 1917 | 2010 | 28 | 99 | 17868.9 | US$8.43 | 3427 |

### The lanes

| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) | Throttles (mean) | Retries (mean) |
|---|---|---|---|---|---|---|
| 1,000 pages | lane1 | 0 / 11 | 213 | 3,520,900 | 12 | 5.7 |
| 1,000 pages | lane2 | 0 / 0 | 71 | 1,082,000 | 0 | 2.5 |
| 4,000 pages | lane1 | 95 / 184 | 618 | 4,875,000 | 183 | 23.2 |
| 4,000 pages | lane2 | 0 / 0 | 114 | 1,887,600 | 0 | 10.2 |
| 5 bundles of 4,000 pages | lane1 | 669 / 1310 | 1000 | 5,382,000 | 1338 | 116.4 |
| 5 bundles of 4,000 pages | lane2 | 0 / 0 | 260 | 3,513,200 | 0 | 55.1 |

## Scenario: lane 1 at 20M (lane 1 20,000,000, lane 2 20,000,000 weighted tokens a minute)

### B9 latency gates (modelled)

| Case | Gate | Modelled P95 | Verdict |
|---|---|---|---|
| 1,000 pages | Pages visible, P95 at or under 90 s | 26 s | inside |
| 1,000 pages | All pages checked, P95 under 300 s | 415 s | outside |
| 4,000 pages | Pages visible, P95 at or under 90 s | 78 s | inside |
| 4,000 pages | All pages checked, P95 under 300 s | 576 s | outside |
| 5 bundles of 4,000 pages | All pages checked, P95 under 300 s | 1164 s | outside |

### The bundle's clock (seconds)

| Case | Complete P50 | P90 | P95 | P99 | First page P95 | First page checked P95 | Pages unfinished at 300 s (mean) | Model cost per 1,000 pages | Complete P95 if the limiter holds `max_tokens` |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 318 | 403 | 415 | 465 | 13 | 81 | 3.0 | US$8.44 | 424 |
| 4,000 pages | 487 | 562 | 576 | 613 | 28 | 96 | 269.8 | US$8.37 | 698 |
| 5 bundles of 4,000 pages | 1021 | 1123 | 1164 | 1249 | 28 | 98 | 15868.7 | US$8.43 | 1902 |

### The lanes

| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) | Throttles (mean) | Retries (mean) |
|---|---|---|---|---|---|---|
| 1,000 pages | lane1 | 0 / 0 | 194 | 3,720,000 | 0 | 5.7 |
| 1,000 pages | lane2 | 0 / 0 | 69 | 1,132,000 | 0 | 2.5 |
| 4,000 pages | lane1 | 19 / 62 | 719 | 8,850,300 | 129 | 23.2 |
| 4,000 pages | lane2 | 0 / 0 | 174 | 2,743,300 | 0 | 10.2 |
| 5 bundles of 4,000 pages | lane1 | 307 / 587 | 1000 | 9,868,400 | 1251 | 116.4 |
| 5 bundles of 4,000 pages | lane2 | 0 / 0 | 318 | 4,993,900 | 0 | 53.4 |

## How to read it

- A throttle is a call held back by the minute quota or request limit, counted once per call.
- The limiter never passes the minute quota. Except in the last column of the clock table, it is the best case: it counts each call at what it will settle at, as if it knew every answer's length. The last column counts it at the most it could settle at until it ends.
- A failed call is charged its input only; a truncated one is charged all of `max_tokens`.
- Each sweep question is its own call for one page. A QA re-run adds load and is not waited for.
- Peak reservation is input plus `max_tokens`, unweighted, over calls in flight.
- Queue wait runs from a call being formed to its admission; waiting to fill a batch is not in it.
- Pages visible is when the last page is rendered.
- Cost is model calls only: no OCR, storage or compute.
- Not modelled: tokens per day, burst limits beyond the minute window, lane 3, the lane 0 skip (taken as 0), polling limits, recorded OCR arrivals (synthetic latencies stand in).

## Inputs

| Input | Value | Source |
|---|---|---|
| runs | 100 | synthetic |
| limiter_hold | settled | synthetic |
| deadline_s | 300 | modelled |
| gates.visible_p95_s | 90 | modelled |
| gates.complete_p95_s | 300 | modelled |
| scenarios[0].name | lane 1 at 5M | synthetic |
| scenarios[0].lane1_tpm | 5000000 | synthetic |
| scenarios[0].lane2_tpm | 20000000 | modelled |
| scenarios[1].name | lane 1 at 10M | synthetic |
| scenarios[1].lane1_tpm | 10000000 | synthetic |
| scenarios[1].lane2_tpm | 20000000 | modelled |
| scenarios[2].name | lane 1 at 20M | synthetic |
| scenarios[2].lane1_tpm | 20000000 | synthetic |
| scenarios[2].lane2_tpm | 20000000 | modelled |
| batching.pages_per_call | 5 | modelled |
| batching.max_wait_s | 5.0 | synthetic |
| escalation.check_rate | 0.15 | synthetic |
| escalation.risk_rate | 0.1 | synthetic |
| escalation.sweep_rate | 0.25 | synthetic |
| escalation.sweep_unresolved_share | 0.2 | synthetic |
| escalation.qa_rate | 0.03 | synthetic |
| escalation.run_pages | 20 | synthetic |
| escalation.hard_run_share | 0.2 | synthetic |
| escalation.hard_multiplier | 3.0 | synthetic |
| lanes.lane1.tpm | 10000000 | synthetic |
| lanes.lane1.rpm | 10000 | synthetic |
| lanes.lane1.concurrency | 1000 | synthetic |
| lanes.lane1.weight | 10 | modelled |
| lanes.lane1.input_tokens_per_page | 1500 | modelled |
| lanes.lane1.cache_write_share | 0.0 | synthetic |
| lanes.lane1.sweep_input_tokens | 900 | synthetic |
| lanes.lane1.max_tokens.batch | 12000 | modelled |
| lanes.lane1.max_tokens.sweep | 1000 | synthetic |
| lanes.lane1.max_tokens.retry | 16000 | synthetic |
| lanes.lane1.error_rate | 0.01 | synthetic |
| lanes.lane1.truncation_rate | 0.005 | synthetic |
| lanes.lane1.max_retries | 3 | synthetic |
| lanes.lane1.output_tokens_per_page_samples | [700, 900, 1000, 1100, 1100, 1200, 1300, 1500] | synthetic |
| lanes.lane1.sweep_output_tokens_samples | [150, 250, 300, 500] | synthetic |
| lanes.lane1.service_samples | [[0.8, 110], [1.0, 100], [1.0, 87], [1.2, 87], [1.5, 80], [2.0, 70], [3.0, 55]] | synthetic |
| lanes.lane1.price_input_usd_per_million | 0.11 | modelled |
| lanes.lane1.price_output_usd_per_million | 0.55 | modelled |
| lanes.lane2.tpm | 20000000 | modelled |
| lanes.lane2.rpm | 40000 | modelled |
| lanes.lane2.concurrency | 400 | synthetic |
| lanes.lane2.weight | 5 | modelled |
| lanes.lane2.input_tokens_per_page | 1500 | modelled |
| lanes.lane2.cache_write_share | 0.0 | synthetic |
| lanes.lane2.sweep_input_tokens | 900 | synthetic |
| lanes.lane2.max_tokens.batch | 12000 | modelled |
| lanes.lane2.max_tokens.sweep | 1000 | synthetic |
| lanes.lane2.max_tokens.retry | 16000 | synthetic |
| lanes.lane2.error_rate | 0.01 | synthetic |
| lanes.lane2.truncation_rate | 0.005 | synthetic |
| lanes.lane2.max_retries | 3 | synthetic |
| lanes.lane2.output_tokens_per_page_samples | [700, 900, 1000, 1100, 1100, 1200, 1300, 1500] | synthetic |
| lanes.lane2.sweep_output_tokens_samples | [150, 250, 300, 500] | synthetic |
| lanes.lane2.service_samples | [[1.0, 100], [1.2, 90], [1.5, 87], [1.5, 87], [2.0, 75], [2.5, 65], [4.0, 50]] | synthetic |
| lanes.lane2.price_input_usd_per_million | 3.3 | modelled |
| lanes.lane2.price_output_usd_per_million | 16.5 | modelled |
| clock.scan_s | 5.0 | synthetic |
| clock.scan_s_per_1000_pages | 5.0 | synthetic |
| clock.split_s | 3.0 | synthetic |
| clock.render_pages_per_s | 80.0 | synthetic |
| clock.ocr_pages_per_request | 16 | modelled |
| clock.ocr_submit_per_s | 15.0 | modelled |
| clock.ocr_latency_samples_s | [10, 14, 18, 20, 25, 30, 45, 70] | synthetic |
| clock.persist_s | 2.0 | synthetic |
| clock.copies_s_per_1000_pages | 4.0 | synthetic |
| clock.gaps_s | 2.0 | synthetic |
| clock.missing_documents_s | 5.0 | synthetic |
