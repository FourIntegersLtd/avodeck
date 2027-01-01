# P1h, first round of fixes

Branch `slice/0-lane-run`, PR #498. Act as foundation-owner. Same paths and session rules as `P1h.md`. The router itself is being fixed on `slice/a-lane-wiring` (`P1f-fixes-3.md`): do not touch it here. Merge that branch in when it has the fix, and give the figures again.

There is one paid run, so a figure that misleads or a saved file that cannot be used costs the whole run.

## Must fix

1. **The recorded run cannot show the router working.** `CommittedClient` (`lanes_live.py:429-494`) gives entries that span only a fact's words and leaves out mandatory fields, so pages fail coverage and completeness for reasons no live model would cause. Give whole-page entries and every mandatory field the page's words hold.
2. **Replay with other thresholds misses saved lane-2 answers**, because the key hashes a whole batch's text (`:192`, `:372`). Save and replay lane-2 answers per page. Any replay with unanswered requests above zero is marked PARTIAL at the top of the report, with the count.
3. **A stopped paid run cannot be resumed** (`:761`). Add `--resume SAVED`: serve saved answers first, pay only for the rest, and count what was already spent toward the same `--max-pounds`.
4. **Partial figures mislead** (`lanes_report.py:113`, `:254`). Score only pages that were read, show "N of 900 pages", and send pages in an order shuffled with a fixed seed so a stop leaves a fair sample.
5. **Router recall flatters the router** (`lanes_report.py:152-162`). Count only check and sweep escalations as the router's catches, not the risk list or the blind sample. Say "not measured" under a stated minimum sample. Raise `LANE_QA_SAMPLE_RATE` for this run only so the minimum is reached, and show the added cost in the estimate.
6. **The first-call check** must be keyed on model, task and schema, not model alone (`:282`, `:332`): each pair's first request goes alone.
7. **A stream that breaks with no usage reported is charged nothing** (`:311`, `:325`). Charge its full reservation.
8. **The case cost guard could pause the run** at 36M tokens for 900 pages (`:95`). Set it for this run from the money limit, and test that it does not pause a full run. The money limit stays the only stop.
9. **Your test `test_the_recorded_run_fills_every_figure_and_replays_to_the_same_scores` is wrong**: the 18-page subset holds no referral or task, so `recall.clinical_actions` has no data. Drop that one expectation in a `test(evals)` commit, assert it says "not measured", and delete the near-copy in `test_foundation_eval_lanes_subset.py`.
10. **The paid path is untested** (`_Watched`, `_watch`, `:215-274`). Drive `LiveAnthropic(..., transport=<mock>)` through `MeteredClient`: a normal answer, a refused first call, a broken stream, and the limit reached with calls open. No network.

## Tidy

11. `CommittedClient.page` repeats `tests/repository/test_pipeline_lane_wiring_recorded.py:46-125`. Say in the PR which should become the shared helper; do not edit the other slice's test.
12. Replace the sleep-based ordering test with an `asyncio.Event`; make the "no data" assertions check the printed words; remove the `lane_of` identity dict and the unused `Meter.calls`; simplify `halt`.
13. `except ValueError` at `:781` prints "cannot run" after money may have been spent. Narrow it to the checks made before the first call. After that, always save and say what was spent.
14. One comment on why `sweep_metrics.measure` is not used.

## Acceptance

The `--recorded` command over all 900 pages exits 0. In the PR give: escalation rate by reason, router recall with its sample, requests, and the cost estimate for the paid run with its basis. Then stop a recorded run half way, resume it, and show the same scores as an unbroken run.
