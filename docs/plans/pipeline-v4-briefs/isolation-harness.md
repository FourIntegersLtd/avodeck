# The isolation tests must reach the page-review routes

**Goal.** The tenant-isolation tests prove that no one can read or change another case's data through any route. They
do not know the routes in `api/app/features/reader/review_routes.py` (P2b), so five of them fail before they reach the
lookup they are meant to test. Teach the harness these routes, so the tests prove it.

Read `docs/plans/pipeline-v4-briefs/preflight-api.md` ("Failures this branch causes" and "Other failures") first.

Branch `fix/v4-isolation-harness`, from `origin/build/pipeline-v4`; draft PR against `build/pipeline-v4`.
Paths you may change: `api/tests/security/`, `api/tests/support/`, and for part 2 only
`api/tests/**/test_pipeline_error_in_flight.py`. Every other path is off limits, `api/app/` included.

## Part 1: the harness

It needs, for these routes: a valid body for the three POSTs (`result_hash` from the seeded fact or region, not a
made-up value, where the route compares it), a recorded page read for the sender, `PIPELINE_PROGRESSIVE_READY` on for
these routes only, and a seeded region. Use the harness's existing way of giving a route its body and its seed rows.

- Never add a route to a skip or exempt list, never widen an accepted status, and never change what an existing
  assertion requires. This is set-up only. If a test can pass only with such a change, stop and say why in the PR.
- Show that the tests now reach the lookup: for each of the four routes, temporarily remove its case or page limit in
  `api/app` (do not commit that), see the isolation test fail, and put it back. Report each in the PR.
- If a route really does let another case's data through, that is a finding: do not fix it, put it first in the PR.
- Check whether the routes added by `slice/a-lane-wiring`, `slice/a-page-events` and `slice/g-supplementary-gate` have
  the same gap (`git diff --name-only origin/build/pipeline-v4...origin/<branch>`, look for new `@router.` lines). List
  any in the PR; do not change those branches.

## Part 2: the timing-dependent test

`test_an_error_keeps_the_calls_in_flight_and_starts_no_more` failed once in a shard, then passed four times alone. Run
it 30 times under `-n 4` load. If the test waits on time rather than on an event, make the wait an event and keep every
assertion as it is. If the code is at fault, change nothing and describe the fault in the PR.

## Checks

ruff, mypy, all of `tests/security` and `tests/guards`, and part 2's file. AGENTS.md rules 3, 6 and 9 are the ones that
bite. Commit as `test(foundation): …`. Tick `docs/spec/reviewer-checklist.md` in the PR.
