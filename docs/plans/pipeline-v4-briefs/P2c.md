# P2c. Report: page manifest, signable check, and the statement of what was reviewed

Branch `slice/f-page-manifest`. Act as report-owner (`.claude/agents/report-owner.md`); for files marked (F), as foundation-owner.

## Goal
Work out whether a report may be signed from one row per page, and refuse a signature if any page changed since the check. Generate decision 0039's statement of what was and was not reviewed from those same rows. Everything is behind `PIPELINE_PROGRESSIVE_READY` (default off); with it off nothing changes.

## Read first
- `docs/decisions/0050-progressive-case-readiness.md`: "Decision" section 4 in full, "Consequences", "Open questions" 3 to 5.
- `docs/decisions/0039*.md` in full.
- `api/app/core/contracts/page_states.py` and `page_reviews.py`: the only way to read another slice's data here.
- `api/app/features/report/`: `routes_final_check.py`, `routes_sign.py`, `signing.py`, `checks.py`, `scope_facts.py`, `scope_unread.py`, `assemble.py` (where 0039 appears); `web/src/capabilities/report/FinalCheck.tsx`, `SignSend.tsx`.
- `docs/spec/permissions.md`, the `add-migration` and `add-endpoint` skills.

## Files you may change
- `supabase/migrations/0623_report_page_manifest.sql`, `0624_*` if you need a second; (F) `9027_foundation_purge_order_page_manifest.sql`. Use these numbers only.
- `api/app/features/report/**`, `web/src/capabilities/report/**`, the report's i18n strings; (F) `contracts/case_tables.py`
- `openapi.json` and the generated web client (`make api-client`)
- `docs/spec/`, `docs/architecture.md` sections 4 and 5 and `docs/slices/F-*.md`, for what you add
- New tests named `test_report_page_manifest*.py`, `test_foundation_page_manifest*.py`, and new web tests beside the components

Every other path is off limits, the pipeline and reader features above all. Never query their tables.

## Build
1. `manifest.py`: `build_manifest(conn, case_id) -> Manifest`, one row for **every** page: state, read status for each role in `blind_read_duties`, fact counts, late facts and whether their acknowledgement is current, open conflicts, duplicates and incomplete facts, region dispositions, own-eyes checks, and whether the page is relied on (a cited fact or clip), excluded, or carried as a limitation. It carries the processing revision number and a hash of its rows. Work from the contracts in a fixed number of queries, whatever the page count.
2. `signable(manifest) -> list[OpenItem]`. Empty means it may be signed. Open items, each with a fixed code, a count and page numbers:
   - processing is not complete (every page `checked` or `failed`, and the case's processing state `ready`);
   - a `failed` page with no own-eyes check of the whole page; where the page is relied on, the check must be the named expert's;
   - an open conflict, possible duplicate or incomplete fact on a cited page;
   - late facts on a page the named expert read, without a current acknowledgement;
   - a region on a cited page with no disposition.
3. The final check stores the revision number and hash it ran on, and lists what is still running or still open in plain words with a link to each page. It never shows only a disabled button.
4. Signing, in one transaction: take the revision with `current_revision(conn, case_id, lock=True)`, refuse with 409 and a fixed code if it is not the one the final check ran on, rebuild the manifest, refuse with 409 if anything is open, then sign and store the revision number, hash and manifest rows with the version. Every existing condition for signing stays, step-up included.
5. `app.report_page_manifests`: append-only, tied to the report version; page IDs, states, counts and codes only, never page text. A limitation in the expert's words stays sealed.
6. The decision 0039 statement is generated from the manifest and nowhere else: pages read, pages processed, pages checked by eye with their outcome, pages that could not be processed, regions disclosed as unresolved. It states counts and page numbers, in the pack's wording, and holds no opinion. With the flag off, the statement is exactly as it is today.

## Tests to write first
`test_the_manifest_has_one_row_for_every_page`; `test_the_manifest_takes_the_same_number_of_queries_for_10_and_200_pages`; one test for each open item, and one showing that settling it clears it; `test_a_delegates_own_eyes_check_does_not_clear_a_page_relied_on`; `test_signing_on_an_old_revision_is_409_and_signs_nothing`; `test_a_page_changed_between_check_and_signature_cannot_slip_through` (two connections); `test_signing_records_the_revision_and_hash`; `test_the_statement_matches_the_manifest_counts`; `test_a_failed_page_is_disclosed_and_never_cited`; `test_a_served_report_keeps_its_manifest_unchanged`; `test_report_code_reads_no_other_slices_table`; `test_deleting_a_case_removes_the_manifest`; `test_nothing_changes_with_the_flag_off`. Web: the list of open items with links; a 409 at signing sends the person back to the final check and says why.

## Acceptance check
Served reports stay locked (rule 8) and the step-up guard passes. Access, row-level security and purge guards pass. Web tests, the accessibility checks and `make check-spec` pass. `make api-client` leaves no difference. If you have no local database, still write the database tests and say that they were not run.

## AGENTS.md rules that matter most here
1 (no opinion), 2 (only verified facts on pages read), 6 (no patient text in logs), 8 (served reports locked), 9 (only the named expert signs), 10 (step-up), 11 (wording from the pack or i18n).

## Rules for this session

- Work only on the branch named above. Create it from `origin/build/pipeline-v4`, not `main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(report): …`. Then write the smallest code that passes and commit as `feat(report): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322.
- Keep to the file list. If another file must change, do not change it: say so in the PR.
- Commit small and push. Open the PR against `build/pipeline-v4` as a **draft** and leave it a draft: the full suite runs once at the end. So run the unit tests for your files, `tests/guards`, `make lint` and `make check-spec` yourself and give each result. Say plainly which tests you could not run (for example, no local database).
- Copy `docs/spec/reviewer-checklist.md` into the PR and tick it. Do not merge. Finish by reporting the PR number.
- Never report a number you did not measure.
