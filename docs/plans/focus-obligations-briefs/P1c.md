# P1c. Shared obligation contract, the blind-read gate and the purge

Branch `slice/0-obligations-contract`, created from `origin/slice/b-version-reads` (P1b, stacked on P1a; both may still be in review). Act as foundation-owner (`.claude/agents/foundation-owner.md`).

## Goal
One shared answer to "which pages must the named expert still read", a blind-read gate tied to the picture the words came from, and a case purge that leaves none of the new rows behind.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P1c".
- `docs/focus-filter-ninth-review.md`: 2 (the tables and 2.5, the query), 3.3, 3.4, 4.1, 4.3, and 7.4 rows (o), (p), (q), (v), (w), (x).
- `api/app/core/contracts/reading.py`, `api/app/core/contracts/case_tables.py`, migration `9022_foundation_purge_focus_ai_reads.sql`.
- On your branch: the pipeline's page version, obligation and ledger migrations, `api/app/features/pipeline/review_obligations.py`, and P1b's migration.

## Know this before you start
- P1a's migrations will be renumbered to `0180`, `0181`, `0182` in review. Refer to tables, never to file numbers. The stored source event `backfill:0168` is renamed with them: use the `legacy` column, never that string.
- Your migration is `9030_foundation_purge_order_page_versions.sql`. The plan's `9024` is out of date.
- The review says five tables. P1a made six: `page_source_versions`, `page_text_versions`, `page_review_obligations`, `page_review_transfers`, `page_review_dispositions`, `case_review_ledgers`. Check the real names on your branch and cover every one.
- The foreign keys are `on delete restrict`, and `page_reads`, `page_pictures_served` and `focus_ai_reads` now point at versions. The purge order must delete each row before the one it points at.
- Obligations, transfers and dispositions refuse update and delete by trigger. Look at how the purge already gets past append-only tables (`page_reads`, `fact_verifications`) and do the same. Do not weaken a trigger for anyone else.
- `FOCUS_OBLIGATIONS` gates only the report check (P1d). The gate change here is not behind a flag.
- `has_read` and `own_read_page_ids` are used outside the gate. Find every caller first. A caller that hides or shows facts must follow the new rule; a caller that counts pages read keeps today's meaning. List each and your choice in the PR.
- The gate answers for the person asking, whatever role the pack gives the duty to. Only the open-obligation query is limited to the named expert.
- Found after the first push: P1a reconciles as the last step inside each pipeline run, so that run's own `finished_at` is always later than `reconciled_at`. P1a's review adds the id of the job that reconciled to `case_review_ledgers` (`reconciled_job_id`). `ledger_state` must not count that job as a run that finished since; every other run still counts. Prove it with a test that runs a real bundle job to its end and then finds the ledger trusted, not only with seeded rows.
- The read policies that named `case.view` are corrected in P1a's own migrations (0180 to 0182) and P2b's (0184) during their reviews, because none has been applied outside a sandbox. Drop `9031` once both are merged in, and keep its test.

## Files you may change
- new `api/app/core/contracts/review_obligations.py`
- `api/app/core/contracts/reading.py`, `api/app/core/contracts/case_tables.py`
- new `supabase/migrations/9030_foundation_purge_order_page_versions.sql` and its down file, if the folder keeps one for this range
- `api/tests/guards/test_foundation_blind_read*.py`, `test_foundation_case_purge.py`, the log and forbidden-word guards: add cases, never loosen one
- new `api/tests/repository/test_foundation_review_obligations*.py`, `api/tests/http/test_foundation_blind_read_versions*.py`
- `api/tests/support/**` only where a fixture page now needs a version for the gate to open: mechanical, listed in the PR
- `docs/architecture.md`, `docs/spec/behaviour-index.md`, `docs/spec/data-dictionary.md`: only the rows this changes

## Build
1. **Contract.** `open_obligations(conn, case_id)` runs the query of 2.5 as written and returns typed rows: obligation id, page id, page number, source version id, origin, label key. Add `ledger_state(conn, case_id)`, which returns reconciled or not by all of 4.3: a missing row, a null `reconciled_at`, `pages_reconciled <> pages_total`, or a pipeline run that finished after `reconciled_at` are each "not reconciled". P1d uses both. Document them in the module docstring. Nothing outside the pipeline writes these tables.
2. **Gate.** `require_page_read` opens only for a read by this person of the source version behind the page's current text version. A read with no version opens it only while the page's current source version is the legacy one. No current text version: shut.
3. **Purge.** Every new table in `PURGE_ORDER` and in `app.case_purge_order()`, in the same order. That includes P2b's `focus_run_results`, `focus_run_events` and `focus_runs` (migration `0184`), deleted in that order, after the obligations and before the focus versions and pages. P2b is PR #507: merge `origin/slice/a-focus-runs`, or the build branch once #507 is in it, before you write `9030`. Test a purge of a case that has a run with events and results, and one with P2a's `focus_job_marks` and `focus_batch_usage` rows if that package is in the build branch.

## Tests to write first
Ninth review 7.4 rows (o), (p), (q), (v), (w), (x), one test for each clause. The query's fixture covers every branch: open, read by the named expert, read by another role, disposed, transferred, legacy read, read of a superseded version. `ledger_state` has one test for each way of being not reconciled. Use the fixture packs.

## Acceptance check
Ninth review 2.5, 3.3, 3.4 and the reading side of 4.3 hold. `make test-core`, every guard, `make test-slice` for `reader`, `pipeline`, `report` and `close`, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
2, 3 (never weaken the gate), 6, 9, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(foundation): …`. Then the smallest code that passes, as `feat(foundation): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
