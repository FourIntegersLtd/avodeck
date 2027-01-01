# Pipeline v4: API preflight of ci-api.yml (1 January 2027)

**Verdict: CI would not pass first time.** Five tenant-isolation tests fail on this branch, all because the test
harness does not know the new page-review routes. No code was changed: each needs a change to tests or test support.
The known T01 failure also remains.

Tested: `build/pipeline-v4` at `ff641404` (it contains all of `origin/main`, so it is what CI would check out).

## Checks

| Check | Result |
|---|---|
| `make check-spec` | pass (173 tables, 303 endpoints) |
| `make -C api lint` | pass |
| `make -C api typecheck` | pass (1506 files) |
| `make -C api packs` | pass (3 combinations) |
| pip-audit 2.10.1 | pass (no known vulnerabilities, 1 ignored) |
| Shard 1 of 6 | 5195 passed, 124 skipped, 4 xfailed |
| Shard 2 | 1 failed (known T01), 3184 passed, 8 skipped, 1 xfailed |
| Shard 3 | 2847 passed, 3 skipped, 2 xfailed |
| Shard 4 | 2013 passed, 2 skipped, 12 xfailed |
| Shard 5 | 5 failed, 3740 passed, 46 skipped, 13 xfailed |
| Shard 6 | 1 failed (timing), 3135 passed, 16 skipped, 11 xfailed |
| `serial_db` | 37 passed |
| Quiet tests | 45 passed |
| `check_tests_ran.py` | pass: 20445 collected, each run exactly once |
| Coverage floor 85 | pass: 97% |
| OpenAPI fuzzing | pass: all five parts exit 0 |
| `check_red_green.py` | not run (another session) |

Total: 20196 passed, 7 failed, 199 skipped, 43 xfailed.

## How this differs from CI

- Shards ran one after another, 4 workers each, on one 4-core machine (about 4 minutes a shard).
- `GITHUB_ACTIONS=true` was set for the test runs: otherwise `-n` refuses to copy a database on port 55322.
  The database here was a throwaway one.
- The embedder and reranker files could not be fetched (huggingface.co is blocked), so 8 tests that CI runs were
  skipped. **Not checked here.**

## Failures this branch causes (left failing: the test side needs the change)

All pass through the isolation harness, which was not taught the routes in `features/reader/review_routes.py`.
Each fails when run alone. The routes are new on this branch, so they cannot fail on `main`.
Owner: `foundation-owner` (`api/tests/security`, `api/tests/support`). None of the slice branches checked changes it.

| Test (`test_foundation_tenant_isolation_*`) | Got | Cause |
|---|---|---|
| cross_case_ids: sub-resource, `POST facts/{fact_id}/resolve` | 422, wants 404 | generated body has no valid `result_hash`; the body also has its own validator |
| cross_case_ids: sub-resource, `POST pages/{page_no}/regions/{region_id}/disposition` | 422, wants 404 | same `result_hash`; then 423 because no page read is set up |
| cross_case_ids: body field, `POST pages/{page_no}/own-eyes` `fact_ids` | 422 for own id | same; then 423 |
| http_routes: named expert, `GET pages/{page_no}/review` | 404 | harness leaves `PIPELINE_PROGRESSIVE_READY` off |
| http_routes: every placeholder seeded | `regions/{region_id}` unseeded | no region in the seeded world |

The harness needs: a valid body for the three POSTs, a recorded page read for the sender, the flag on, and a seeded region.

Temporary probe (reverted, not committed), flag on and a dummy `result_hash`: the `GET .../review` test passes, the
other four still fail as above. By reading `review_routes.py`, the lookups are limited to the case or page, so no
cross-tenant access was seen. The tests that would prove it do not yet reach that lookup.

## Other failures

- `test_pipeline_ai_other_tasks.py::test_T01_the_pipeline_has_exactly_three_model_tasks_and_every_other_step_is_code`:
  known; its fix is on another branch.
- `test_pipeline_error_in_flight.py::test_an_error_keeps_the_calls_in_flight_and_starts_no_more`: **timing-dependent**.
  Failed once in shard 6 (a count of calls differed), then passed alone four times. Nothing changed. It may fail in CI.

`slice/g-supplementary-gate` was not on origin, so it was not checked.
