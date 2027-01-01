# P0b. Stage timings

Branch `slice/a-stage-timings`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`); for the foundation files named below, follow `.claude/agents/foundation-owner.md`.

## Goal
Store how long each pipeline stage takes, with its pages, model calls and tokens, in a table that can be queried. Today these numbers exist only as log lines, so nobody can compare runs or work out percentiles.

## Read first
- `docs/chatgpt-audit-review.md`: "Step 0. Measure and diagnose" item 3, and the two time rows in "B9. Evaluation and gates".
- `docs/architecture.md`: section 7 (pipeline) and section 8.4 (slices).
- `api/app/features/pipeline/steplog.py`: whole file. In `service.py`, every use of `steplog`.
- The `add-migration` skill. `supabase/migrations/9022_foundation_purge_focus_ai_reads.sql` as the pattern for the purge order.

## Files you may change
- `api/app/features/pipeline/steplog.py`, `service.py`, `repo.py`, new `stage_timings.py`
- new `api/tests/{unit,repository}/test_pipeline_stage_timings*.py`
- one new migration in the pipeline range (next free number after the highest `01??` file) and its down file if the folder's convention needs one
- foundation files, for the new table only: one new `90??` purge-order migration, `api/app/core/contracts/case_tables.py`, `docs/architecture.md` section 4, `docs/spec/data-dictionary.md`, `docs/spec/behaviour-index.md`

Every other path is off limits.

## Build
1. One table, one row per job, stage and attempt: case, job, stage, attempt, pages, ms, slowest page ms, model calls, input tokens, output tokens, outcome, started and finished times. Batch child jobs write their own rows, so a total for a run can be added up. Row-level security and worker grants follow the newest pipeline table.
2. Write the row where `steplog` writes its `end` line, from the same numbers. Keep the `start`, `page_failed` and `failed_pages` lines: they are how failures are diagnosed. Remove numbers from the `end` and `batch` lines only if no test or document relies on them.
3. Failing to write a timing must never fail or slow the job: catch it, log the exception class only, carry on.
4. Stage and outcome are fixed labels checked by the database. No free text column.

## Tests to write first
- `test_a_finished_stage_writes_one_row_with_its_counts`
- `test_a_failed_stage_is_recorded_with_its_outcome`
- `test_batch_children_add_up_to_the_run`
- `test_a_timing_that_cannot_be_written_does_not_fail_the_job`
- `test_the_table_has_no_free_text_column`
- `test_purging_a_case_removes_its_timings`
- `test_another_organisation_cannot_read_the_timings`

## Acceptance check
This package has no B9 gate of its own. It supplies the measures "Time to first use: pages visible, P95 at or under 90 s at 1k and 4k pages" and "Time to complete: all pages checked, P95 under 300 s at 1k and 4k". Show in the PR the query that gives the time from upload complete to the end of each stage. `make test-slice S=pipeline`, `make -C api guards`, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
5 (home region), 6 (no patient text: ids, counts and labels only), 9 (row-level security repeats the access check), 11 (nothing hard-coded).

## Rules for this session

- Work only on the branch named above, created from `origin/main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(pipeline): …`. Then write the smallest code that passes and commit as `feat(pipeline): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. For a local database follow `scripts/local_api_env.sh`.
- Do not merge. Commit small, push, open a PR to `main` with `docs/spec/reviewer-checklist.md` copied in and ticked, then report the PR number.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
