# P1f fixes, second round

**Branch** `slice/a-lane-wiring`, draft PR #495. **Paths and rules** as in `P1f.md` and `P1f-fixes.md`. Write a failing test first for each numbered behaviour (`test(pipeline): …`, run it, see it fail for the stated reason), then the smallest fix (`fix(pipeline): …`). **Do not change any existing test.** Recorded answers only, never a live model call. Nothing may change while `PIPELINE_LANES` is off. Line numbers are as at 6d76b88d; LE is `api/app/features/pipeline/lane_extract.py`.

The first round settled items 1 to 6, 9, 11, 12, 13 and 15 to 17. What is left:

## Blocking
1. **The `delete` grant in 0171 breaks an existing test.** `test_pipeline_page_states_db.py::test_the_runtime_roles_hold_only_the_grants_they_need` pins `page_stage_results` as append-only for the worker. The test is right. Remove the grant. Make a new reading supersede the old stage rows without deleting or updating them: add a `reading` number (smallint, default 1) to `page_stage_results`, put it in the unique key, and have everything that asks "is this page already extracted?" or reports figures look only at the page's current reading. Count the current reading from something already stored that changes with each re-read or re-extraction; if nothing is, store it on the page row, which the worker may already update. 0171 is not merged, so edit it in place, with its down file. Both delete statements in repo.py (317, 2089) go.
2. **LE:612-614, repo.py:301-311. A re-read page can double a verified fact.** `settle_facts` moves a checked fact's `word_ids` to the new reading but leaves `occurrence_id`, `entry_anchor` and `field_word_ids` on the old ids. A verified result with occurrence `p1w1` on a page later typed out (`e1…`) no longer matches in `already_held`, so a second, suggested fact is written. The reverse: a refused fact keeps old ids, and if the new reading reuses them for other text, a real new fact is blocked. Compare held facts by kind and checked values with the words they now cite, not by an occurrence id from another reading. Test a verified fact, an edited one and a refused one. Never change a verified fact's value.
3. **LE:923-927, 889. A lasting pause still loses paid answers.** After `cost_guard` trips, a received answer whose page has a sweep candidate calls the model again, pauses again and is dropped; pages lane 1 escalated are dropped when lane 2 pauses. While paused, judge received answers without asking anything new. An answer that can be finished is stored; one that still needs the sweep or a higher lane is kept so that the next run carries on from it without paying for lane 1 again. Reuse what is stored already (`ai_calls`, `page_stage_results`) before adding anything; if that cannot be done without storing model answers somewhere new, store the page with its regions open and its reason recorded, so nothing is lost silently, and say so in the PR.

## Should fix
4. **LE:576. Carry-over across page batches depends on finish order.** If batch 2 finishes first, batch 1's `link` may not write to batch 2's first page, so the link is never made. Each batch links its own first page backwards when the page before is done, and the batch that finishes second makes the missing link within the rules of `batch_write_allowed`. If the guard makes that impossible, do the cross-batch links in the step that runs once after every batch has finished.
5. **LE:582. Wrong link over three pages.** Word ids are local to a page, yet `last` is the highest number, so page 1's `p1w300` beats page 2's own `p1w120`. Choose the last entry of the page itself.
6. **LE:803. Stale regions survive a re-read.** If the new reading is blank, unreadable or fails every lane, the old live regions stay and cite words that are gone. Supersede them whenever the reading changes.
7. **LE:438-439, 521-534. Lane 3 overturns settled regions.** A region lanes 1 and 2 both answered `no_fact` must keep that answer when lane 3 is not asked about it.
8. **`lane_report.py` `_NO_ANSWER`.** A refusal by lane 2 on a blind sample must drop the page from the sample; record the refusal even when the router accepts for want of candidates.
9. **LE:890-893.** Openings of pages already stored are lost if `store` later raises, so neighbours are never linked. Record them before re-raising, or work the link out from stored rows, which also covers a crash.
10. **LE:572-601.** `link` holds the revision lock for the whole job. Take it per page or per small group.
11. **LE:1019-1021.** `BatchRunClosed` from `link` in the `except` branch hides the first error. Keep the original.

## Small
- `docs/architecture.md:325`: the `page_stage_results` row omits the lane columns.
- The flag-off test also compares the facts' lane columns.

## Done when
P1f's acceptance check holds, lint and `make check-spec` pass, and the guards and every pipeline test pass, the grants test included. The PR description lists every item of both rounds with the commit that settles it and no longer says the first list is not worked through.
