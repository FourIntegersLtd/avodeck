Synthetic service times: not evidence that a target is met

# Capacity simulation of the pipeline's clock

Written by `python -m app.evals.capacity_sim_report` from `evals/capacity/synthetic.yaml`; do not edit.
Every figure is modelled, from 100 seeded runs per case up to 1,000 pages in all and 25 for larger ones. Every service time, rate and share is made up.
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
| 4,000 pages | All pages checked, P95 under 300 s | 1516 s | outside, but 0.52 pages a run were given up unchecked |
| 5 bundles of 4,000 pages | Pages visible, P95 at or under 90 s | 300 s | outside |
| 5 bundles of 4,000 pages | All pages checked, P95 under 300 s | 3738 s | outside, but 3.40 pages a run were given up unchecked |

### What binds all pages checked (P95 in seconds with one limit lifted)

These rows assume 0% of lane 1's long pages fit once their group is split; the rest fill the cap however small the group (only a lone page under the wider cap can fit). The last column runs a milder case, where every long page fits once it is alone. Nothing measured says which is nearer.

| Case | As it is | no minute quota or request limit | no concurrency cap | no answer cut off | generation twice as fast | OCR twice as fast | Binding as assumed | Binding if long pages fit alone |
|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 1061 | 1076 | 1061 | 399 | 634 | 1088 | cut-off answers (662 s) | cut-off answers (487 s), from 886 s |
| 4,000 pages | 1516 | 1212 | 1516 | 769 | 903 | 1509 | cut-off answers (747 s) | cut-off answers (520 s), from 1289 s |
| 5 bundles of 4,000 pages | 3738 | 1423 | 3738 | 2915 | 2527 | 3648 | the minute quota or request limit (2315 s) | the minute quota or request limit (2249 s), from 3470 s |

### The bundle's clock (seconds)

| Case | Complete P50 | P90 | P95 | P99 (slowest run where there are under 100) | First page P95 | First page checked P95 | Pages visible P95, scanner cold | Pages unfinished at 300 s (mean) | Model cost per 1,000 pages | Complete P95, limiter never passing the quota | Complete P95, limiter holding `max_tokens` |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 801 | 1040 | 1061 | 1119 | 21 | 83 | 155 | 14.6 | US$8.62 | 1298 | 1428 |
| 4,000 pages | 1296 | 1486 | 1516 | 1533 | 48 | 110 | 228 | 2429.0 | US$8.72 | 2414 | 3088 |
| 5 bundles of 4,000 pages | 3479 | 3649 | 3738 | 3808 | 94 | 548 | 420 | 18374.3 | US$8.74 | 7799 | 11540 |

### The lanes

| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) | Calls held by quota or request limit (mean) | Calls held by the concurrency cap (mean) | Most settled in 60 s, share of quota | Cut-off calls (mean) | Retries (mean) |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | lane1 | 0 / 81 | 198 | 3,736,000 | 8 | 0 | 221% (never passing: 97%) | 3.5 | 4.0 |
| 1,000 pages | lane2 | 0 / 0 | 62 | 1,014,000 | 0 | 0 | 9% (never passing: 5%) | 0.9 | 1.7 |
| 4,000 pages | lane1 | 143 / 374 | 477 | 5,000,000 | 206 | 0 | 301% (never passing: 97%) | 12.5 | 17.0 |
| 4,000 pages | lane2 | 0 / 0 | 74 | 1,246,500 | 0 | 0 | 11% (never passing: 8%) | 4.6 | 7.1 |
| 5 bundles of 4,000 pages | lane1 | 1094 / 2083 | 719 | 5,000,000 | 1901 | 0 | 294% (never passing: 97%) | 73.6 | 78.2 |
| 5 bundles of 4,000 pages | lane2 | 0 / 0 | 129 | 1,561,400 | 0 | 0 | 14% (never passing: 12%) | 26.6 | 39.2 |

### What a cut-off answer is, at 1,000 pages (complete, seconds)

| Cut-off answers | P50 | P95 | Pages given up (mean) | Gate |
|---|---|---|---|---|
| endless | 801 | 1061 | 0.13 | outside |
| long pages fit alone | 645 | 886 | 0.00 | outside |
| long pages fit in 1-2 pages | 532 | 714 | 0.00 | outside |
| none cut off | 335 | 399 | 0.00 | outside |

Every one of these misses the 300 s gate.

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
| Behind the large one | 1246 |

## Scenario: lane 1 at 10M (lane 1 10,000,000, lane 2 20,000,000 weighted tokens a minute)

### B9 latency gates (modelled)

| Case | Gate | Modelled P95 | Verdict |
|---|---|---|---|
| 1,000 pages | Pages visible, P95 at or under 90 s | 35 s | inside |
| 1,000 pages | All pages checked, P95 under 300 s | 1119 s | outside, but 0.13 pages a run were given up unchecked |
| 4,000 pages | Pages visible, P95 at or under 90 s | 108 s | outside |
| 4,000 pages | All pages checked, P95 under 300 s | 1273 s | outside, but 0.52 pages a run were given up unchecked |
| 5 bundles of 4,000 pages | Pages visible, P95 at or under 90 s | 300 s | outside |
| 5 bundles of 4,000 pages | All pages checked, P95 under 300 s | 2401 s | outside, but 3.40 pages a run were given up unchecked |

### What binds all pages checked (P95 in seconds with one limit lifted)

These rows assume 0% of lane 1's long pages fit once their group is split; the rest fill the cap however small the group (only a lone page under the wider cap can fit). The last column runs a milder case, where every long page fits once it is alone. Nothing measured says which is nearer.

| Case | As it is | no minute quota or request limit | no concurrency cap | no answer cut off | generation twice as fast | OCR twice as fast | Binding as assumed | Binding if long pages fit alone |
|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 1119 | 1076 | 1119 | 330 | 611 | 1061 | cut-off answers (788 s) | cut-off answers (565 s), from 895 s |
| 4,000 pages | 1273 | 1212 | 1273 | 524 | 741 | 1310 | cut-off answers (750 s) | cut-off answers (510 s), from 1034 s |
| 5 bundles of 4,000 pages | 2401 | 1423 | 2401 | 1590 | 1554 | 2336 | the minute quota or request limit (978 s) | the minute quota or request limit (934 s), from 2155 s |

### The bundle's clock (seconds)

| Case | Complete P50 | P90 | P95 | P99 (slowest run where there are under 100) | First page P95 | First page checked P95 | Pages visible P95, scanner cold | Pages unfinished at 300 s (mean) | Model cost per 1,000 pages | Complete P95, limiter never passing the quota | Complete P95, limiter holding `max_tokens` |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 780 | 1041 | 1119 | 1173 | 21 | 83 | 155 | 5.6 | US$8.62 | 1115 | 1191 |
| 4,000 pages | 1098 | 1235 | 1273 | 1322 | 48 | 110 | 228 | 935.0 | US$8.71 | 1669 | 2033 |
| 5 bundles of 4,000 pages | 2146 | 2317 | 2401 | 2546 | 94 | 276 | 420 | 16950.5 | US$8.75 | 4392 | 6246 |

### The lanes

| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) | Calls held by quota or request limit (mean) | Calls held by the concurrency cap (mean) | Most settled in 60 s, share of quota | Cut-off calls (mean) | Retries (mean) |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | lane1 | 0 / 15 | 198 | 3,736,000 | 4 | 0 | 115% (never passing: 94%) | 3.5 | 4.0 |
| 1,000 pages | lane2 | 0 / 0 | 68 | 1,117,400 | 0 | 0 | 10% (never passing: 8%) | 1.0 | 1.6 |
| 4,000 pages | lane1 | 60 / 115 | 646 | 10,000,000 | 121 | 0 | 284% (never passing: 94%) | 12.5 | 17.0 |
| 4,000 pages | lane2 | 0 / 0 | 133 | 2,412,400 | 0 | 0 | 20% (never passing: 11%) | 4.6 | 7.3 |
| 5 bundles of 4,000 pages | lane1 | 484 / 885 | 986 | 10,000,000 | 1277 | 0 | 279% (never passing: 93%) | 73.6 | 78.2 |
| 5 bundles of 4,000 pages | lane2 | 0 / 0 | 157 | 2,394,400 | 0 | 0 | 23% (never passing: 21%) | 28.1 | 37.4 |

### What a cut-off answer is, at 1,000 pages (complete, seconds)

| Cut-off answers | P50 | P95 | Pages given up (mean) | Gate |
|---|---|---|---|---|
| endless | 780 | 1119 | 0.13 | outside |
| long pages fit alone | 630 | 895 | 0.00 | outside |
| long pages fit in 1-2 pages | 532 | 733 | 0.00 | outside |
| none cut off | 295 | 330 | 0.00 | outside |

Every one of these misses the 300 s gate.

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
| Behind the large one | 938 |

## Scenario: lane 1 at 20M (lane 1 20,000,000, lane 2 20,000,000 weighted tokens a minute)

### B9 latency gates (modelled)

| Case | Gate | Modelled P95 | Verdict |
|---|---|---|---|
| 1,000 pages | Pages visible, P95 at or under 90 s | 35 s | inside |
| 1,000 pages | All pages checked, P95 under 300 s | 1076 s | outside, but 0.13 pages a run were given up unchecked |
| 4,000 pages | Pages visible, P95 at or under 90 s | 108 s | outside |
| 4,000 pages | All pages checked, P95 under 300 s | 1252 s | outside, but 0.52 pages a run were given up unchecked |
| 5 bundles of 4,000 pages | Pages visible, P95 at or under 90 s | 300 s | outside |
| 5 bundles of 4,000 pages | All pages checked, P95 under 300 s | 1767 s | outside, but 3.40 pages a run were given up unchecked |

### What binds all pages checked (P95 in seconds with one limit lifted)

These rows assume 0% of lane 1's long pages fit once their group is split; the rest fill the cap however small the group (only a lone page under the wider cap can fit). The last column runs a milder case, where every long page fits once it is alone. Nothing measured says which is nearer.

| Case | As it is | no minute quota or request limit | no concurrency cap | no answer cut off | generation twice as fast | OCR twice as fast | Binding as assumed | Binding if long pages fit alone |
|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 1076 | 1076 | 1076 | 330 | 614 | 1061 | cut-off answers (746 s) | cut-off answers (556 s), from 886 s |
| 4,000 pages | 1252 | 1212 | 1252 | 476 | 705 | 1245 | cut-off answers (777 s) | cut-off answers (488 s), from 964 s |
| 5 bundles of 4,000 pages | 1767 | 1423 | 1767 | 963 | 1099 | 1668 | cut-off answers (804 s) | cut-off answers (560 s), from 1523 s |

### The bundle's clock (seconds)

| Case | Complete P50 | P90 | P95 | P99 (slowest run where there are under 100) | First page P95 | First page checked P95 | Pages visible P95, scanner cold | Pages unfinished at 300 s (mean) | Model cost per 1,000 pages | Complete P95, limiter never passing the quota | Complete P95, limiter holding `max_tokens` |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | 786 | 1014 | 1076 | 1123 | 21 | 83 | 155 | 5.4 | US$8.62 | 1076 | 1087 |
| 4,000 pages | 1079 | 1212 | 1252 | 1298 | 48 | 110 | 228 | 252.0 | US$8.72 | 1332 | 1582 |
| 5 bundles of 4,000 pages | 1518 | 1691 | 1767 | 1850 | 94 | 162 | 420 | 15009.6 | US$8.75 | 2699 | 3652 |

### The lanes

| Case | Lane | Queue wait P50 / P95 (s) | Peak calls in flight | Peak reservation (tokens) | Calls held by quota or request limit (mean) | Calls held by the concurrency cap (mean) | Most settled in 60 s, share of quota | Cut-off calls (mean) | Retries (mean) |
|---|---|---|---|---|---|---|---|---|---|
| 1,000 pages | lane1 | 0 / 0 | 198 | 3,736,000 | 0 | 0 | 58% (never passing: 58%) | 3.5 | 4.0 |
| 1,000 pages | lane2 | 0 / 0 | 69 | 1,156,400 | 0 | 0 | 11% (never passing: 11%) | 1.0 | 1.6 |
| 4,000 pages | lane1 | 0 / 83 | 726 | 13,817,900 | 37 | 0 | 190% (never passing: 91%) | 12.5 | 17.0 |
| 4,000 pages | lane2 | 0 / 0 | 194 | 3,478,300 | 0 | 0 | 28% (never passing: 13%) | 4.7 | 6.6 |
| 5 bundles of 4,000 pages | lane1 | 180 / 377 | 1000 | 18,876,500 | 1126 | 613 | 261% (never passing: 90%) | 73.6 | 78.2 |
| 5 bundles of 4,000 pages | lane2 | 0 / 0 | 264 | 4,299,400 | 0 | 0 | 36% (never passing: 29%) | 28.5 | 36.4 |

The synthetic concurrency cap, not only the quota, holds calls back in: 5 bundles of 4,000 pages, lane1 (1,000 calls).

### What a cut-off answer is, at 1,000 pages (complete, seconds)

| Cut-off answers | P50 | P95 | Pages given up (mean) | Gate |
|---|---|---|---|---|
| endless | 786 | 1076 | 0.13 | outside |
| long pages fit alone | 630 | 886 | 0.00 | outside |
| long pages fit in 1-2 pages | 529 | 716 | 0.00 | outside |
| none cut off | 294 | 330 | 0.00 | outside |

Every one of these misses the 300 s gate.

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
| Behind the large one | 928 |

## How to read it

- Each lane is one queue, first come, first served, across bundles. A retry, half of a cut-off call, a sweep question and a lane 2 call all join the back, so a small bundle waits behind a large one. This is the simulation's policy, not a decision about the product's.
- What binds: each limit is lifted on its own and the P95 run again. Two limits close together can each look small, because the other then holds.
- Draws are keyed on pages and calls, but which pages share a lane 2 or split call depends on timing. A P95 over a rare long tail also moves with the seeds, by up to about 165 s here: differences of that size between columns, rows or scenarios are noise, including a run that is slower with more quota.
- A page runs long at the truncation rate, so a longer answer is cut off more often. A page that fits once split is answered with a full batch cap of tokens. A cut-off group is split in half and each half asked in turn; a lone page is asked once with the wider cap; a lane 1 page still cut off goes to lane 2, and a lane 2 page is given up.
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
| runs_large | 25 | synthetic |
| noise_s | 165 | modelled |
| limiter_hold | reservation | modelled |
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
| lanes.lane1.truncation_fits_split_share | 0.0 | synthetic |
| lanes.lane1.truncation_fits_group_pages | 1 | synthetic |
| lanes.lane1.max_retries | 3 | synthetic |
| lanes.lane1.output_tokens_per_page_samples | [700, 900, 1000, 1100, 1100, 1200, 1300, 1500] | synthetic |
| lanes.lane1.sweep_output_tokens_samples | [150, 250, 300, 500] | synthetic |
| lanes.lane1.service_samples | [[0.8, 110], [1.0, 100], [1.0, 87], [1.2, 87], [1.5, 80], [2.0, 70], [3.0, 55]] | synthetic |
| lanes.lane1.price_input_usd_per_million | 0.11 | modelled |
| lanes.lane1.price_output_usd_per_million | 0.55 | modelled |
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
| lanes.lane2.truncation_fits_split_share | 0.0 | synthetic |
| lanes.lane2.truncation_fits_group_pages | 1 | synthetic |
| lanes.lane2.max_retries | 3 | synthetic |
| lanes.lane2.output_tokens_per_page_samples | [700, 900, 1000, 1100, 1100, 1200, 1300, 1500] | synthetic |
| lanes.lane2.sweep_output_tokens_samples | [150, 250, 300, 500] | synthetic |
| lanes.lane2.service_samples | [[1.0, 100], [1.2, 90], [1.5, 87], [1.5, 87], [2.0, 75], [2.5, 65], [4.0, 50]] | synthetic |
| lanes.lane2.price_input_usd_per_million | 3.3 | modelled |
| lanes.lane2.price_output_usd_per_million | 16.5 | modelled |
| small_bundle.pages | 200 | synthetic |
| small_bundle.after_s | 60.0 | synthetic |
| sensitivity.truncation_rates | [0.0, 0.001, 0.002, 0.005] | synthetic |
| sensitivity.pages_per_call | [2, 3, 5] | synthetic |
| sensitivity.fits_group_pages | [1, 2] | synthetic |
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
