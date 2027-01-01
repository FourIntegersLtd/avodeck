# P2a. Screening measurement

Branch `slice/a-focus-marks`, created from `build/focus-obligations`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`).

## Goal
Record, for every focused-review screening job, when each of four marks is reached and what every AI batch cost, so that the batch sizer (P4a) and the founder's benchmark have real numbers, and so that the expert can be shown honest progress later (P3b). Numbers only; no content.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" item 6 and "P2a".
- `docs/focus-filter-sixth-review.md`: section D.1 (the four marks) and D.4 (wording, for the key names only; no screen work here).
- `docs/focus-filter-ninth-review.md`: 6.1 to 6.3 (what the sizer needs: output tokens per row and per batch, input tokens per entry, request count, 429s).
- `api/app/features/pipeline/steplog.py` (`logged_step`, `batch_usage`, `tap_usage`: the existing usage tap), `focus_read_job.py` (`read_focus_entries`, `_note_model`), `focus_read_repo.py` (`store_batch`, `run_of`), and the `ai_calls` table's migration (`grep -l ai_calls supabase/migrations/*.sql`).

## Know this before you start
- Every number here is measured on recorded answers. Recorded answers carry no real thinking tokens or latency; mark such a field "not measurable on recordings" in the output file and never fill it with zero.
- The marks: `sorted_at` (deterministic sort finished), `first_ai_answer_at` (first batch stored), `screened_at` (every eligible non-core entry has a terminal status), `core_graded_at` (optional core grading finished, null if not run). Each is recorded once per job; a rerun is a new job.
- Per batch: input tokens, output tokens, thinking tokens, wall time, limiter wait, 429 count, entries in the batch, issues in the group. Per entry and per issue, output tokens are derived from the stored results, not asked of the model.
- No content: never log or store page text, word ids, fingerprints, prompts or answers in the new columns or in the report file.
- A measurement that cannot be written never fails the job.

## Files you may change
- `api/app/features/pipeline/{focus_read_job,focus_read_repo,steplog,batches}.py`
- one new migration `supabase/migrations/0171_pipeline_focus_marks.sql` if columns are needed (check `ls supabase/migrations | tail`; `0168` to `0170` belong to P1a, which may not have merged yet, so do not depend on their tables)
- new `api/app/features/pipeline/focus_measure.py`
- new tests `api/tests/unit/test_pipeline_focus_marks*.py`, `api/tests/repository/test_pipeline_focus_tokens*.py`
- new `evals/focus-measurement.md`
- spec rows for any new column: `docs/spec/data-dictionary.md`, `docs/architecture.md` section 4

Every other path is off limits. No prompt, schema or batch-size change; no screen; nothing under `api/app/core/`.

## Build
1. Marks: four nullable `timestamptz` columns on the focus job's progress row (or a small `focus_job_marks` table keyed by job if the progress row is not a table), written once each with `coalesce(existing, now())`.
2. Per batch: extend the `ai_calls` row the usage tap already writes (or add a sibling row) with entries, issues in group, limiter wait ms, 429 count, wall ms. Thinking tokens where the provider reports them; null otherwise.
3. `focus_measure.py`: pure functions that, from stored results, give output tokens per entry and per issue per batch, and the estimate-versus-billed input factor (seventh review D.2) once billed input exists. On recordings the billed figure is absent: report "not measurable on recordings".
4. A command `python -m app.features.pipeline.focus_measure <case_id>` that writes counts to stdout for `evals/focus-measurement.md`. Run it on the synthetic bundle's recorded run and paste the table into the file with the exact commands used.
5. `evals/focus-measurement.md`: what was measured, what each column means, which fields are not measurable on recordings, and the exact reproduction commands. Counts, token numbers and timings only.

## Tests to write first
Unit (`api/tests/unit/test_pipeline_focus_marks.py`):
- `test_each_mark_is_recorded_once_and_not_moved_by_a_second_write`
- `test_core_graded_at_stays_null_when_core_grading_does_not_run`
- `test_a_failed_measurement_write_never_fails_the_job`
- `test_output_tokens_per_entry_and_per_issue_add_up_to_the_batch_total`
- `test_the_report_holds_no_text_word_ids_or_fingerprints`

Repository (`api/tests/repository/test_pipeline_focus_tokens.py`):
- `test_every_batch_row_holds_input_output_entries_issues_wait_and_429_count`
- `test_thinking_tokens_are_null_not_zero_when_the_provider_gives_none`

## Acceptance check
The numbers named in ninth review 6.1 to 6.3 that can be measured on recordings exist in the database and in `evals/focus-measurement.md`, each marked measured or not measurable on recordings. Existing focus tests pass unchanged. No content in any new column or log line.

## AGENTS.md rules that matter most here
5 (model ids from cell config, untouched), 6 (no patient text in logs or output), 11 (nothing hard-coded).

## Rules for this session
- Work only on the branch named above, created from `build/focus-obligations`. Use the `tdd-feature` skill, and `add-migration` if a migration is needed.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(pipeline): …`. Then write the smallest code that passes and commit as `feat(pipeline): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. For a local database follow `scripts/local_api_env.sh`.
- Do not merge. Commit small, push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, then report the PR number.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
