# P2s. Storage and contract for page states and lane results

Branch `slice/a-page-state-contract`. Act as pipeline-owner (`.claude/agents/pipeline-owner.md`); for files marked (F), as foundation-owner.

## Goal
Build the one database and API contract that the streaming, reader and report packages all need, so that they can be built at the same time. This package stores and serves states, regions and unresolved facts. It does not change how the pipeline runs.

## Read first
- `docs/decisions/0050-progressive-case-readiness.md`: "Decision" sections 1 to 4, and "Consequences".
- `docs/decisions/0049-escalation-by-verification.md`: "3. The recall sweep" (reason labels), "4. Merge, never replace" (rules 2, 7, 8 and the last line).
- `docs/architecture.md`: section 4 (data model) and section 5 (API), by heading. `docs/spec/state-machines.md`: "Page (`pages`)" and the facts section. The `add-migration` and `add-endpoint` skills.
- `api/app/core/contracts/facts.py`, `citations.py`, `reading.py`, `case_tables.py`; `api/app/features/pipeline/router.py`, `repo.py` (`store_extraction`), `fact_seal.py`.

## Files you may change
- `supabase/migrations/0169_pipeline_page_states.sql`; `0170_pipeline_lane_results.sql`; (F) `9025_foundation_purge_order_page_states.sql`. Use these numbers: other sessions hold the next ones.
- New `api/app/features/pipeline/page_states_repo.py`, `page_states_routes.py`, `page_states_schemas.py`; `router.py` only to include the routes
- (F) New `api/app/core/contracts/page_states.py`; `contracts/facts.py` only for the citable rule in step 5; `contracts/case_tables.py`; `core/config.py` only for `PIPELINE_PROGRESSIVE_READY`; `api/.env.example`
- `openapi.json` and the generated web client (`make api-client`)
- `docs/spec/state-machines.md`, `data-dictionary.md`, `behaviour-index.md`, `permissions.md` and `docs/architecture.md` sections 4 and 5, for what you add; `docs/slices/A-pipeline.md`, for the tables and endpoints
- New `api/tests/**/test_pipeline_page_states*.py`, `test_foundation_page_states*.py`

Every other path is off limits, `service.py` above all.

## Build
1. `app.pages.state`: `cut`, `words_available`, `extracted`, `checked`, `failed`, with `state_reason` (`ocr_failed` or `extraction_failed`, only when failed) and `state_changed_at`. Existing rows are filled from what the page already has. A database trigger refuses a move that is not allowed. Allowed: cut → words_available or failed; words_available → extracted or failed; extracted → checked or failed; failed → cut or words_available (a retry); checked or extracted → words_available (the page is read again). Nothing else. Write the table into `state-machines.md`.
2. `app.cases.processing_state`, internal: `uploading`, `security_check`, `pages_available`, `reading`, `extracting`, `checking`, `ready`, `attention_needed`. It never replaces the case's own status.
3. `app.processing_revisions` (case, number, hash, created_at), append-only. The number rises by one, under a lock on the case, whenever the system changes a page's state, its facts or its regions. The hash covers the page states, fact IDs and versions, and region IDs. It is for audit: comparisons use the number.
4. Lane results:
   - `app.page_stage_results`, unique on (page_id, stage, stage_version), with the answer IDs behind it;
   - `app.page_regions`: page, word IDs, reason (the six labels of ADR 0049), created_at, superseded_at. Word IDs and labels only, never text;
   - on `app.facts`: `occurrence_id`, `entry_anchor`, `field_word_ids`, `alternate_word_ids`, `conflict_word_ids`, `answer_ids`. These hold field names and word IDs, never values: a value is rebuilt from the page's words;
   - `app.fact_possible_duplicates` (fact, other fact, resolved_at).
5. `app.facts.needs_resolution`, a set drawn from `incomplete`, `conflict`, `possible_duplicate`, `late`, empty by default. `citable_facts()` and every server path that verifies a fact refuse one whose set is not empty, with a fixed code. `late` is set when the system adds or changes a fact on a page the named expert has already read. The reader package clears entries through `resolve_fact(...)` in the contract, which a database rule allows only together with the event that settles it. Leave a clear hook for that event, since the reader's table does not exist yet.
6. `contracts/page_states.py`, used by the later packages: `advance_page(conn, page_id, to, reason=None)`, `set_processing_state(conn, case_id, state)`, `record_revision(conn, case_id) -> ProcessingRevision`, `current_revision(conn, case_id, lock=False)`, `page_states(conn, case_id)`, `page_regions(conn, page_id)`, `resolve_fact(conn, fact_id, item)`. With `lock=True` the revision cannot change until the transaction ends.
7. Endpoints, each calling `require_case_access`: `GET /v1/cases/{case_id}/page-states` (revision number, counts, and each page's number and state; the failure reason is not included, since ADR 0050 shows it only to support) and `GET /v1/cases/{case_id}/pages/{n}/regions`, which returns 423 until the person has read the page, as the facts route does: a region is a hint about what the page holds.
8. `PIPELINE_PROGRESSIVE_READY`, off by default. With it off, no existing response changes.
9. Row-level security on every new table, grants for `app_api` and `app_worker` as small as they can be, and every new case table in `CASE_TABLES`, `PURGE_ORDER` and the 9025 purge migration.

## Tests to write first
Each allowed move and each refused one, at the database; `test_existing_pages_get_a_state`; `test_a_failed_page_needs_a_reason_and_no_other_page_has_one`; `test_two_changes_at_once_get_two_revision_numbers`; `test_a_locked_revision_cannot_move`; `test_regions_are_locked_until_the_page_is_read` (423); `test_someone_outside_the_case_gets_404`; `test_the_failure_reason_is_not_in_the_response`; `test_a_fact_needing_resolution_cannot_be_cited_or_verified` (one case per item); `test_a_fact_added_after_the_page_was_read_is_late`; `test_no_new_column_holds_page_text`; `test_deleting_a_case_removes_every_new_row`; `test_nothing_changes_with_the_flag_off`.

## Acceptance check
The blind-read, access, row-level security and purge guard tests pass. `make check-spec` passes. `make api-client` leaves no difference. If you have no local database, still write the database tests and say that they were not run.

## AGENTS.md rules that matter most here
2 (provenance), 3 (blind read enforced by the server), 6 (no patient text in logs or in unsealed columns), 8 (served reports locked), 9 (access check and row-level security), 11 (nothing hard-coded).

## Rules for this session

- Work only on the branch named above. Create it from `origin/build/pipeline-v4`, not `main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(pipeline): …`. Then write the smallest code that passes and commit as `feat(pipeline): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322.
- Keep to the file list. If another file must change, do not change it: say so in the PR.
- Commit small and push. Open the PR against `build/pipeline-v4` as a **draft** and leave it a draft: the full suite runs once at the end. So run the unit tests for your files, `tests/guards`, `make lint` and `make check-spec` yourself and give each result. Say plainly which tests you could not run (for example, no local database).
- Copy `docs/spec/reviewer-checklist.md` into the PR and tick it. Do not merge. Finish by reporting the PR number.
- Never report a number you did not measure.
