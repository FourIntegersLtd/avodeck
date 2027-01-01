# P1f router share: first round of review findings (PR #500)

Branch `slice/a-router-share`, PR #500, base `slice/a-lane-wiring`. The router's logic was reviewed and is sound;
the items below are what is left. Paths you may change: `api/app/features/pipeline/` (`lanes.py`, `lane_extract.py`,
`point.py` only), `api/app/evals/miss_profile.py`, the tests named here, `docs/decisions/0049-escalation-by-verification.md`,
`docs/spec/data-dictionary.md`. Every other path is off limits. Another session is working on `slice/a-lane-wiring`:
do not push to that branch.

Order: commit the tests first (`test(pipeline): …`), see each new one fail for the right reason, then the code
(`fix(pipeline): …`). Do not change any test other than as items 1, 3 and 4 say.

## Must fix

1. `api/tests/repository/test_pipeline_lane_second.py:185` still asserts `"refused_value" in found[0][1]`. ADR 0049 has
   no such check, only the rejected share, and the case refuses one fact of two. Expect `"rejected_share"`. Change only
   that expectation. Search the tests for any other `refused_value` left and list what you find in the PR.
2. `lane_extract.py`, `read` and `_faulted`: a fact that lost a field or is incomplete, and is then removed by
   `_without_names`, leaves the faulted count but stays in the offered count. Under 40 words, a page with one fact, one
   field refused and the other citing only the patient's name, is offered 1, faulted 0: accepted with no escalation.
   Count such a fact as faulted. A fact removed only because it was a name stays unfaulted, as the slice document says.
   Test both.
3. `test_pipeline_lane_wiring.py`, `test_one_refusal_in_ten_is_accepted_recorded_and_left_to_the_sweep`: every sweep
   request holds the whole page, so `"Urea" in r.text` proves nothing. Assert that Urea's word IDs are in the part after
   `=== REGIONS ===`, or in the report's flagged list.
4. Same test: sampling is off in `lane_kit`, so the `if report["lane_reached"] == 1` and the comment about random
   sampling are wrong. Assert no reasons, lane 1 and the stored codes, with no condition.

## Also fix

5. `_faulted` has no test of its own count. Add a fact that both lost a field and is incomplete, and assert the number
   the router receives, so that a double count fails.
6. Leave facts whose every word is crossed out on the page out of the offered count: one refused fact and four crossed
   out ones is 1 of 1, not 1 of 5. Test it. Say in ADR 0049 that the share is over the facts offered from words that
   are not crossed out.
7. Replace the parallel `hurt` tuple with a field on `PointedFact` beside `incomplete` (`field_refused: bool`), rename
   `lost` to `refused_whole`, and rename the router's `facts_kept`/`facts_refused` to `facts_sound`/`facts_faulted`.
   Changing those names in this branch's own new tests, and in `outcome(...)` helpers, is allowed: names only.
8. `page_analysis.refusal_codes` must hold refusals and crossed-out drops only. `field_elsewhere` (the field was kept)
   and `role_not_printed` are neither: name the two in one constant in `point.py` and leave them out when storing. Add
   the lanes' refusal codes to that column's row in `docs/spec/data-dictionary.md`.
9. `api/app/evals/miss_profile.py` (about :353-365 and :463-470) keeps its own copy of the router's signals, with the
   old rules. Make it call the router's functions where it can; otherwise match them: `no_facts` is below the floor only
   when the entry share is low or a region is open, and the rejected share counts each faulted fact once. Say in the PR
   how the router recall figure changes on the recorded data.
10. ADR 0049: say that a region the sweep answered with "no fact" counts as closed, and that such pages (no facts from
    the main call, every region answered "no fact") are counted separately in the evaluation so that the paid run can
    show whether that is safe. Add that count to the miss profile if it is a few lines; otherwise note it in the PR.

## Checks before you finish

Merge the newest `origin/slice/a-lane-wiring`. Then: ruff, mypy, `python scripts/check_spec.py`, every
`tests/**/test_pipeline_lane*`, `test_pipeline_point*`, the miss profile's tests and `tests/guards`. Report the numbers,
and the share of recorded pages that escalate, with the reasons.
