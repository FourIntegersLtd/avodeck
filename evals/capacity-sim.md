Synthetic service times: not evidence that a target is met

# Capacity simulation of the pipeline's clock

Written by `python -m app.evals.capacity_sim_report` from `evals/capacity/synthetic.yaml`; do not edit.
Every figure is modelled, from 100 seeded runs per case. Every service time, rate and share is made up.
Lane quotas are scenarios, not known AWS limits.
It has not been checked against a timed run, so no figure here sizes a limiter, a pool or a quota request.

Unless a column says otherwise, the limiter is the one in `app/core/ai/lane_quota.py`: an open call counts
its reservation until it ends, then what it settled at for 60 s. That lets the settled tokens of a minute
pass the quota (see the lane tables).

## Scenario: lane 1 at 5M (lane 1 5,000,000, lane 2 20,000,000 weighted tokens a minute)

### B9 latency gates (modelled)

| Case | Gate | Modelled P95 | Verdict |
|---|---|---|---|
| 1,000 pages | Pages visible, P95 at or under 90 s | 35 s | inside |
| 1,000 pages | All pages checked, P95 under 300 s | 1061 s | outside, but 0.13 pages a run were given up unchecked |
| 4,000 pages | Pages visible, P95 at or under 90 s | 108 s | outside |
| 4,000 pages | All pages checked, P95 under 300 s | 1541 s | outside, but 0.52 pages a run were given up unchecked |
| 5 bundles of 4,000 pages | Pages visible, P95 at or under 90 s | 310 s | outside |
| 5 bundles of 4,000 pages | All pages checked, P95 under 300 s | 3674 s | outside, but 2.86 pages a run were given up unchecked |

### What binds all pages checked (P95 in seconds with one limit lifted)

| Case | As it is | no minute quota or request limit | no concurrency cap | no answer cut off | generation twice as fast | OCR twice as fast | Binding constraint |
|---|---|---|---|---|---|---|---|
| 1,000 pages | 1061 | 1076 | 1061 | 399 | 634 | 1088 | cut-off answers (662 s) |
| 4,000 pages | 1541 | 1225 | 1541 | 774 | 932 | 1510 | cut-off answers (767 s) |
| 5 bundles of 4,000 pages | 3674 | 1405 | 3674 | 2914 | 2521 | 3654 | the minute quota or request limit (2269 s) |

### The bundle's clock (seconds)

| Case | Complete P50 | P90 | P95 | P99 | First page P95 | First page checked P95 | Pages visible P95, scanner cold | Pages unfinished at 300 s (mean) | Model cost per 1,000 pages | Complete P95, limiter never passing the quota | Complete P95, limiter holding `max_tokens` |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 801 | 1040 | 1061 | 1119 | 21 | 83 | 155 | 14.6 | US$8.62 | 1298 | 1428 |
| 4,000 pages | 1306 | 1494 | 1541 | 1677 | 48 | 110 | 228 | 2407.9 | US$8.61 | 2383 | 3100 |
| 5 bundles of 4,000 pages | 3498 | 3637 | 3674 | 3803 | 97 | 569 | 430 | 18375.6 | US$8.64 | 7776 | 11519 |

### The lanes

| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) | Calls held by quota or request limit (mean) | Calls held by the concurrency cap (mean) | Most settled in 60 s, share of quota | Cut-off calls (mean) | Retries (mean) |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | lane1 | 0 / 81 | 198 | 3,736,000 | 8 | 0 | 221% (never passing: 97%) | 3.5 | 4.0 |
| 1,000 pages | lane2 | 0 / 0 | 62 | 1,014,000 | 0 | 0 | 9% (never passing: 5%) | 0.9 | 1.7 |
| 4,000 pages | lane1 | 143 / 374 | 489 | 5,000,000 | 207 | 0 | 308% (never passing: 97%) | 14.7 | 15.8 |
| 4,000 pages | lane2 | 0 / 0 | 76 | 1,324,500 | 0 | 0 | 12% (never passing: 8%) | 4.5 | 7.0 |
| 5 bundles of 4,000 pages | lane1 | 1096 / 2084 | 719 | 5,000,000 | 1887 | 0 | 307% (never passing: 97%) | 77.2 | 78.0 |
| 5 bundles of 4,000 pages | lane2 | 0 / 0 | 133 | 1,561,400 | 0 | 0 | 14% (never passing: 12%) | 22.3 | 37.6 |

### Sensitivity at 1,000 pages (complete, seconds)

| Changed | P50 | P95 | Pages given up (mean) |
|---|---|---|---|
| Truncation rate 0.0 a page | 335 | 399 | 0.00 |
| Truncation rate 0.001 a page | 801 | 1061 | 0.13 |
| Truncation rate 0.002 a page | 913 | 1123 | 0.30 |
| Truncation rate 0.005 a page | 1019 | 1278 | 0.59 |
| Pages per call 2 | 556 | 744 | 0.13 |
| Pages per call 3 | 674 | 915 | 0.13 |
| Pages per call 5 | 801 | 1061 | 0.13 |

### Small bundle behind a large one (200 pages, uploaded 60 s after a 4,000-page one)

| Small bundle | Complete P95 from its own upload (s) |
|---|---|
| Alone | 852 |
| Behind the large one | 1269 |

## Scenario: lane 1 at 10M (lane 1 10,000,000, lane 2 20,000,000 weighted tokens a minute)

### B9 latency gates (modelled)

| Case | Gate | Modelled P95 | Verdict |
|---|---|---|---|
| 1,000 pages | Pages visible, P95 at or under 90 s | 35 s | inside |
| 1,000 pages | All pages checked, P95 under 300 s | 1119 s | outside, but 0.13 pages a run were given up unchecked |
| 4,000 pages | Pages visible, P95 at or under 90 s | 108 s | outside |
| 4,000 pages | All pages checked, P95 under 300 s | 1325 s | outside, but 0.52 pages a run were given up unchecked |
| 5 bundles of 4,000 pages | Pages visible, P95 at or under 90 s | 310 s | outside |
| 5 bundles of 4,000 pages | All pages checked, P95 under 300 s | 2357 s | outside, but 2.86 pages a run were given up unchecked |

### What binds all pages checked (P95 in seconds with one limit lifted)

| Case | As it is | no minute quota or request limit | no concurrency cap | no answer cut off | generation twice as fast | OCR twice as fast | Binding constraint |
|---|---|---|---|---|---|---|---|
| 1,000 pages | 1119 | 1076 | 1119 | 330 | 611 | 1061 | cut-off answers (788 s) |
| 4,000 pages | 1325 | 1225 | 1325 | 518 | 759 | 1357 | cut-off answers (806 s) |
| 5 bundles of 4,000 pages | 2357 | 1405 | 2350 | 1588 | 1534 | 2325 | the minute quota or request limit (952 s) |

### The bundle's clock (seconds)

| Case | Complete P50 | P90 | P95 | P99 | First page P95 | First page checked P95 | Pages visible P95, scanner cold | Pages unfinished at 300 s (mean) | Model cost per 1,000 pages | Complete P95, limiter never passing the quota | Complete P95, limiter holding `max_tokens` |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 780 | 1041 | 1119 | 1173 | 21 | 83 | 155 | 5.6 | US$8.62 | 1115 | 1191 |
| 4,000 pages | 1103 | 1273 | 1325 | 1378 | 48 | 110 | 228 | 890.9 | US$8.60 | 1669 | 2054 |
| 5 bundles of 4,000 pages | 2161 | 2304 | 2357 | 2546 | 97 | 281 | 430 | 16953.4 | US$8.65 | 4341 | 6170 |

### The lanes

| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) | Calls held by quota or request limit (mean) | Calls held by the concurrency cap (mean) | Most settled in 60 s, share of quota | Cut-off calls (mean) | Retries (mean) |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | lane1 | 0 / 15 | 198 | 3,736,000 | 4 | 0 | 115% (never passing: 94%) | 3.5 | 4.0 |
| 1,000 pages | lane2 | 0 / 0 | 68 | 1,117,400 | 0 | 0 | 10% (never passing: 8%) | 1.0 | 1.6 |
| 4,000 pages | lane1 | 60 / 116 | 671 | 10,000,000 | 120 | 0 | 286% (never passing: 99%) | 14.7 | 15.8 |
| 4,000 pages | lane2 | 0 / 0 | 143 | 2,527,100 | 0 | 0 | 22% (never passing: 11%) | 4.5 | 6.8 |
| 5 bundles of 4,000 pages | lane1 | 485 / 889 | 1000 | 10,000,000 | 1275 | 2 | 281% (never passing: 99%) | 77.2 | 78.0 |
| 5 bundles of 4,000 pages | lane2 | 0 / 0 | 164 | 2,405,000 | 0 | 0 | 23% (never passing: 21%) | 23.4 | 36.0 |

The synthetic concurrency cap, not only the quota, holds calls back in: 5 bundles of 4,000 pages, lane1 (1,000 calls).

### Sensitivity at 1,000 pages (complete, seconds)

| Changed | P50 | P95 | Pages given up (mean) |
|---|---|---|---|
| Truncation rate 0.0 a page | 295 | 330 | 0.00 |
| Truncation rate 0.001 a page | 780 | 1119 | 0.13 |
| Truncation rate 0.002 a page | 899 | 1139 | 0.30 |
| Truncation rate 0.005 a page | 971 | 1278 | 0.59 |
| Pages per call 2 | 547 | 725 | 0.13 |
| Pages per call 3 | 651 | 932 | 0.13 |
| Pages per call 5 | 780 | 1119 | 0.13 |

### Small bundle behind a large one (200 pages, uploaded 60 s after a 4,000-page one)

| Small bundle | Complete P95 from its own upload (s) |
|---|---|
| Alone | 852 |
| Behind the large one | 998 |

## Scenario: lane 1 at 20M (lane 1 20,000,000, lane 2 20,000,000 weighted tokens a minute)

### B9 latency gates (modelled)

| Case | Gate | Modelled P95 | Verdict |
|---|---|---|---|
| 1,000 pages | Pages visible, P95 at or under 90 s | 35 s | inside |
| 1,000 pages | All pages checked, P95 under 300 s | 1076 s | outside, but 0.13 pages a run were given up unchecked |
| 4,000 pages | Pages visible, P95 at or under 90 s | 108 s | outside |
| 4,000 pages | All pages checked, P95 under 300 s | 1272 s | outside, but 0.52 pages a run were given up unchecked |
| 5 bundles of 4,000 pages | Pages visible, P95 at or under 90 s | 310 s | outside |
| 5 bundles of 4,000 pages | All pages checked, P95 under 300 s | 1722 s | outside, but 2.86 pages a run were given up unchecked |

### What binds all pages checked (P95 in seconds with one limit lifted)

| Case | As it is | no minute quota or request limit | no concurrency cap | no answer cut off | generation twice as fast | OCR twice as fast | Binding constraint |
|---|---|---|---|---|---|---|---|
| 1,000 pages | 1076 | 1076 | 1076 | 330 | 614 | 1061 | cut-off answers (746 s) |
| 4,000 pages | 1272 | 1225 | 1272 | 476 | 748 | 1231 | cut-off answers (796 s) |
| 5 bundles of 4,000 pages | 1722 | 1405 | 1709 | 963 | 1079 | 1694 | cut-off answers (759 s) |

### The bundle's clock (seconds)

| Case | Complete P50 | P90 | P95 | P99 | First page P95 | First page checked P95 | Pages visible P95, scanner cold | Pages unfinished at 300 s (mean) | Model cost per 1,000 pages | Complete P95, limiter never passing the quota | Complete P95, limiter holding `max_tokens` |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 786 | 1014 | 1076 | 1123 | 21 | 83 | 155 | 5.4 | US$8.62 | 1076 | 1087 |
| 4,000 pages | 1067 | 1244 | 1272 | 1303 | 48 | 110 | 228 | 233.8 | US$8.60 | 1392 | 1524 |
| 5 bundles of 4,000 pages | 1516 | 1683 | 1722 | 1852 | 97 | 168 | 430 | 14982.7 | US$8.66 | 2637 | 3556 |

### The lanes

| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) | Calls held by quota or request limit (mean) | Calls held by the concurrency cap (mean) | Most settled in 60 s, share of quota | Cut-off calls (mean) | Retries (mean) |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | lane1 | 0 / 0 | 198 | 3,736,000 | 0 | 0 | 58% (never passing: 58%) | 3.5 | 4.0 |
| 1,000 pages | lane2 | 0 / 0 | 69 | 1,156,400 | 0 | 0 | 11% (never passing: 11%) | 1.0 | 1.6 |
| 4,000 pages | lane1 | 0 / 82 | 726 | 13,817,900 | 38 | 0 | 190% (never passing: 93%) | 14.7 | 15.8 |
| 4,000 pages | lane2 | 0 / 0 | 204 | 3,596,100 | 0 | 0 | 30% (never passing: 15%) | 4.5 | 6.8 |
| 5 bundles of 4,000 pages | lane1 | 180 / 378 | 1000 | 18,876,500 | 1121 | 683 | 261% (never passing: 94%) | 77.2 | 78.0 |
| 5 bundles of 4,000 pages | lane2 | 0 / 0 | 267 | 4,486,200 | 0 | 0 | 36% (never passing: 29%) | 24.0 | 35.5 |

The synthetic concurrency cap, not only the quota, holds calls back in: 5 bundles of 4,000 pages, lane1 (1,000 calls).

### Sensitivity at 1,000 pages (complete, seconds)

| Changed | P50 | P95 | Pages given up (mean) |
|---|---|---|---|
| Truncation rate 0.0 a page | 294 | 330 | 0.00 |
| Truncation rate 0.001 a page | 786 | 1076 | 0.13 |
| Truncation rate 0.002 a page | 893 | 1123 | 0.30 |
| Truncation rate 0.005 a page | 985 | 1229 | 0.59 |
| Pages per call 2 | 540 | 733 | 0.13 |
| Pages per call 3 | 651 | 887 | 0.13 |
| Pages per call 5 | 786 | 1076 | 0.13 |

### Small bundle behind a large one (200 pages, uploaded 60 s after a 4,000-page one)

| Small bundle | Complete P95 from its own upload (s) |
|---|---|
| Alone | 852 |
| Behind the large one | 904 |

## How to read it

- Each lane is one queue, first come, first served, across bundles. A retry, half of a cut-off call, a sweep question and a lane 2 call all join the back, so a small bundle waits behind a large one. This is the simulation's policy, not a decision about the product's.
- What binds: each limit is lifted on its own and the P95 run again. Two limits close together can each look small, because the other then holds.
- Draws are keyed on pages and calls, but which pages share a lane 2 or split call depends on timing. A P95 over a rare long tail also moves with the seeds, by tens of seconds at 1,000 pages: differences of that size between columns, rows or scenarios are noise, including a run that is slower with more quota.
- A page runs long at the truncation rate, so a longer answer is cut off more often. A cut-off group is split in half and each half asked in turn; a lone page is asked once with the wider cap; a lane 1 page still cut off goes to lane 2, and a lane 2 page is given up.
- A failed call gives its tokens back to the quota and its input is still in the cost; a cut-off one settles at all of its cap.
- A throttle is a call held back by the minute quota or request limit, counted once per call.
- Most settled in 60 s is the worst run's, by the time each call ended. Over 100% means the provider would be admitting nothing new until it fell.
- Each sweep question is its own call for one page. A QA re-run adds load and is not waited for.
- Peak reservation is input plus `max_tokens`, unweighted, over calls in flight.
- Queue wait runs from a call being formed to its admission; waiting to fill a batch is not in it.
- Pages visible is when a bundle's last page is rendered, with the virus scanner warm. Its spread comes from the made-up scan and render samples.
- Pages visible with the scanner cold adds the whole wake allowance, as if the upload gave the scanner no head start. It is arithmetic on that allowance; the real wake time is unmeasured.
- Workers each scan and split one bundle at a time and share one render rate.
- Cost is model calls only: no OCR, storage or compute.
- Not modelled: tokens per day, burst and in-flight token limits, lane 3, the lane 0 skip (taken as 0), polling limits, a second ask for a refused or thin page, escalation of a lane 1 call that failed after its retries, recorded OCR arrivals (synthetic latencies stand in).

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
| lanes.lane1.truncation_rate | 0.001 | synthetic |
| lanes.lane1.truncation_fits_wider_share | 0.5 | synthetic |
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
| lanes.lane2.truncation_rate | 0.001 | synthetic |
| lanes.lane2.truncation_fits_wider_share | 0.5 | synthetic |
| lanes.lane2.max_retries | 3 | synthetic |
| lanes.lane2.output_tokens_per_page_samples | [700, 900, 1000, 1100, 1100, 1200, 1300, 1500] | synthetic |
| lanes.lane2.sweep_output_tokens_samples | [150, 250, 300, 500] | synthetic |
| lanes.lane2.service_samples | [[1.0, 100], [1.2, 90], [1.5, 87], [1.5, 87], [2.0, 75], [2.5, 65], [4.0, 50]] | synthetic |
| lanes.lane2.price_input_usd_per_million | 3.3 | modelled |
| lanes.lane2.price_output_usd_per_million | 16.5 | modelled |
| small_bundle.pages | 200 | synthetic |
| small_bundle.after_s | 60.0 | synthetic |
| clock.scan_s | 5.0 | synthetic |
| clock.scan_s_per_1000_pages | 5.0 | synthetic |
| clock.split_s | 3.0 | synthetic |
| clock.workers | 2 | synthetic |
| clock.render_pages_per_s_per_worker | 40.0 | synthetic |
| clock.scan_factor_samples | [0.8, 0.9, 1.0, 1.0, 1.1, 1.3, 1.8] | synthetic |
| clock.render_factor_samples | [0.8, 0.9, 1.0, 1.0, 1.1, 1.2, 1.5] | synthetic |
| clock.clamd_cold_wake_s | 120 | modelled |
| clock.ocr_pages_per_request | 16 | modelled |
| clock.ocr_submit_per_s | 15.0 | modelled |
| clock.ocr_latency_samples_s | [10, 14, 18, 20, 25, 30, 45, 70] | synthetic |
| clock.persist_s | 2.0 | synthetic |
| clock.copies_s_per_1000_pages | 4.0 | synthetic |
| clock.gaps_s | 2.0 | synthetic |
| clock.missing_documents_s | 5.0 | synthetic |
