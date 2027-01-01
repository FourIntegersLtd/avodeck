# P1a. Page versions and obligation tables

Branch `slice/a-page-versions`, created from `build/focus-obligations`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`), and as foundation-owner for the three foundation files named below only.

## Goal
Give every page two version histories (the picture the expert sees, the words the AI reads), an append-only ledger of what must be read and why, the rules that carry those obligations across straightening, splits and confirmed duplicates, a per-case reconciliation ledger, and stale-safe storing of AI results. No screen, no endpoint, no prompt and no report check changes in this package. With the flag off, the expert notices nothing.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P1a".
- `docs/focus-filter-ninth-review.md`: sections 1 (schema, all of it), 2 (obligations, transfers, dispositions, transfer rules), 4.1 and 4.3 (backfill, ledger), 5 (stale results), 7.4 rows (a) to (l), (h), (w).
- `docs/architecture.md`: heading "4" (data model) for where to add the tables, and "10" for the pipeline's behaviour rules.
- Precedents: `supabase/migrations/0136_pipeline_page_batches.sql` (composite FK on `pages`), `0164_pipeline_focus_ai_read_claims.sql`, `0159_*` (tries reset), any `*_append_only*` trigger in `supabase/migrations/`.
- `api/app/features/pipeline/focus_read_repo.py` (`claim`, `store_batch`, `release`), `repo.py` around line 846 (entries deleted on re-extraction), `duplicates.py` (`same_content`, `originals`), `api/app/core/crypto.py` (`DataKey`).

## Know this before you start
- A page's picture and its words change independently. Only a new picture (ingest, straighten, split, altered file) needs a new expert read. A re-OCR writes a text version only and moves no obligation.
- Obligation rows are never updated or deleted. "Open" is computed, never stored. Do not add a status column.
- No foreign key from an obligation to `record_entries`; entries are deleted on re-extraction. Store `entry_id` plain plus the snapshot columns.
- The words fingerprint is an HMAC-SHA256 under a key derived from the case data key, over the stored words in `n` order, no normalisation. It is patient-class data: never in a log, Sentry or test output. Extend the log guard's column list.
- `T06B_MAX_ISSUES = 20` in `api/app/features/setup/ai_tasks.py` is not a cap on issues per case. Do not add one.
- This package writes no `ai_positive` obligation. That writer is P2c.
- Migration numbers are fixed: `0168`, `0169`, `0170`. Run `ls supabase/migrations | tail` first; if one is taken, stop and report it.

## Files you may change
- new `supabase/migrations/0168_pipeline_page_versions.sql`, `0169_pipeline_review_obligations.sql`, `0170_pipeline_review_ledgers.sql`
- new `api/app/features/pipeline/page_versions.py`, `review_obligations.py`, `review_reconcile.py`
- `api/app/features/pipeline/{repo,service,wiring,straighten,split,duplicates,focus_read_repo,focus_read_job}.py`, only where a version or obligation must be written
- new tests `api/tests/repository/test_pipeline_page_versions*.py`, `test_pipeline_review_obligations*.py`, `test_pipeline_focus_stale*.py`, `api/tests/unit/test_pipeline_words_fingerprint*.py`
- Foundation files, as foundation-owner: new `api/app/core/words_fingerprint.py`; the `FOCUS_OBLIGATIONS` setting (default off) in `api/app/core/config.py`; the log guard's list of forbidden column names under `api/tests/guards/`
- `docs/architecture.md` section 4, `docs/spec/data-dictionary.md`, `docs/spec/behaviour-index.md`, `docs/spec/state-machines.md` (the two new `focus_ai_reads` statuses): one row per new table or status

Every other path is off limits. In particular: nothing under `api/app/features/reader/`, `api/app/features/report/`, `api/app/core/contracts/` (P1b and P1c have them), no prompt, no `packs/`, no `90??` migration.

## Build
1. **0168.** `pages unique (id, case_id)`. `page_source_versions` and `page_text_versions` exactly as ninth review 1.2 and 1.3: columns, `unique (id, page_id, case_id)`, `unique (page_id, source_event)`, composite FKs `on delete restrict`, partial unique index on current rows. Grants: worker insert and `superseded_at` update, api select. RLS select through `app.can_access_case(case_id, 'case.view')`. Backfill per 4.1: one source version per existing page (`source_event = 'backfill:0168'`, `legacy = true`, `from_at = now()`, `picture_sha256` null) and one text version from current words with the fingerprint computed by the first worker pass (null is not allowed, so the backfill computes it in the migration if the key is reachable; otherwise it queues the reconciliation job to fill it and the text version is inserted by that job. Say which you did in the PR).
2. **`words_fingerprint.py`.** One function taking the case `DataKey` and the ordered word rows, returning 32 bytes. Deterministic serialisation of `word_id, n, polygon (eight floats as stored), text bytes, handwritten, struck`. Unit tests: any field change changes the output; order by `n` is enforced; the repr and str of the result never contain the bytes.
3. **`page_versions.py`.** Writers: `new_source_version(conn, page, event, sha, rotation, straightened)` supersedes the current row and inserts, in one transaction, then calls the carry rules (step 5). `new_text_version(conn, page, event, words)` supersedes and inserts with the fingerprint. Call sites: ingest render, straighten, split (each half a first version), altered file (PV-07 path), every write of `app.ocr_words`. Each is idempotent through `(page_id, source_event)`.
4. **0169.** The three tables exactly as 2.1 to 2.3, with `page_review_obligations_once` using `coalesce(…, uuid_nil())` (spell out the zero uuid if the function is missing). Append-only triggers raise on update and delete. Grants: worker insert; api select; api insert on dispositions only for `page_removed`.
5. **`review_obligations.py`.** `add(conn, …)` inserts `on conflict do nothing`. Core and processing-exception writers: every entry the pack marks as read in full (the same rule `_core_read_in_full` uses today, read through the existing pipeline code, not by importing report) gets a `core` obligation on its page's current source version; a wordless entry, OCR-failed page or extraction-failed page gets `processing_exception` with a `label_key` from a fixed small set (`no_words`, `ocr_failed`, `extraction_failed`, `too_long`). Transfer rules exactly as 2.4: new source version copies open obligations with one transfer row each and disposes the old as `transferred`; split copies to every half; duplicate transfers only when `duplicate_status = 'confirmed'` and both `picture_sha256` and `words_fingerprint` are equal; text change alone transfers nothing. "Open" for these writers uses a local query identical to ninth review 2.5 (P1c later moves it to the contract; leave a comment saying so).
6. **0170.** `case_review_ledgers` as 4.3. `focus_ai_reads.status` gains `not_eligible` and `stale`; `not_eligible_reason` check in (`no_words`, `too_long`); `text_version_id` on `focus_ai_reads` and `focus_ai_read_claims`, composite FK to `page_text_versions`.
7. **Stale handling** in `focus_read_repo.py`: `claim` records the current `text_version_id`; `store_batch` locks the claims `for update`, compares with the current text version, stores `read` when equal and `stale` when not, with the try not consumed and the entry re-queued. Follow ninth review 5 exactly.
8. **`review_reconcile.py`.** A job, queued for every case at 0170 and after every pipeline run, that ensures every page has a current source and text version, writes core and processing-exception obligations for every page's current versions, and updates the ledger row. Idempotent: a second run changes nothing.
9. `FOCUS_OBLIGATIONS` in config, default off, read nowhere in this package except tests that prove it exists.
10. Spec rows, then `make check-spec`.

## Tests to write first
Repository (`api/tests/repository/test_pipeline_page_versions.py`):
- `test_same_page_and_event_twice_gives_one_version` (a)
- `test_two_current_versions_for_one_page_is_refused` (b)
- `test_content_a_b_a_gives_three_versions_with_distinct_ids` (c)
- `test_version_of_another_page_or_case_is_refused_by_fk` (d)
- `test_backfill_gives_one_legacy_version_per_page_dated_at_migration` (g)
- `test_straighten_split_altered_each_write_a_source_version_and_reocr_a_text_version_only`

Repository (`test_pipeline_review_obligations.py`):
- `test_update_or_delete_of_obligation_transfer_or_disposition_raises` (e)
- `test_deleting_the_entry_leaves_the_obligation_and_its_snapshot` (e)
- `test_deleting_a_referenced_page_or_version_is_restricted` (e)
- `test_same_obligation_key_twice_gives_one_row` (f)
- `test_wordless_entry_gets_not_eligible_and_an_exception_obligation_in_one_transaction` (h)
- `test_straighten_carries_open_obligations_not_satisfied_ones_and_disposes_old` (i)
- `test_split_carries_each_open_obligation_to_both_halves` (j)
- `test_duplicate_transfers_only_when_picture_and_words_both_match` (k)
- `test_text_change_alone_transfers_nothing`
- `test_transferred_disposition_needs_at_least_one_transfer_row`
- `test_page_removed_disposition_without_aal2_is_refused`
- `test_reconcile_job_fills_ledger_and_is_idempotent`
- `test_pre_migration_legacy_read_does_not_satisfy_a_post_migration_obligation` (g, 4.1)

Repository (`test_pipeline_focus_stale.py`):
- `test_stale_claim_stores_stale_writes_no_obligation_keeps_try_and_requeues` (l), two connections, deterministic, ephemeral Supabase only
- `test_fresh_claim_on_the_new_text_version_is_accepted`

Unit (`api/tests/unit/test_pipeline_words_fingerprint.py`):
- `test_any_word_field_change_changes_the_fingerprint`
- `test_fingerprint_is_keyed_per_case`
- `test_fingerprint_never_appears_in_repr_or_logs`

Guards: extend the log guard test so `words_fingerprint` and `picture_sha256` are forbidden in log lines (w).

## Acceptance check
Ninth review 7.2 and 7.4 rows (a) to (l), (v) excepted (P1c does purge order). Every new FK is `on delete restrict`. `make test-slice S=pipeline`, the guards, `make lint` and `make check-spec` pass under the fixture packs. With `FOCUS_OBLIGATIONS` unset, every existing pipeline and report test still passes unchanged.

## AGENTS.md rules that matter most here
2 (provenance unchanged), 6 (no fingerprints, word text or names in logs), 9 (RLS on every new table), 11 (labels and read-in-full rules from packs, nothing hard-coded).

## Rules for this session
- Work only on the branch named above, created from `build/focus-obligations`. Use the `tdd-feature` and `add-migration` skills.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(pipeline): …`. Then write the smallest code that passes and commit as `feat(pipeline): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. For a local database follow `scripts/local_api_env.sh`.
- Do not merge. Commit small, push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, then report the PR number.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
