# P2b. Reader: page states, late facts, and the expert's own look

Branch `slice/b-page-states`. Act as reader-owner (`.claude/agents/reader-owner.md`); for files marked (F), as foundation-owner.

## Goal
Show the expert what the system has and has not done with each page, and record the expert's answers as events: late facts acknowledged, conflicts and duplicates settled, unresolved regions settled, a page checked by their own eyes. Everything is behind `PIPELINE_PROGRESSIVE_READY` (default off); with it off nothing changes.

## Read first
- `docs/decisions/0050-progressive-case-readiness.md`: "Decision" sections 2, 3 and 4, "Consequences" and "Open questions" 2 to 5.
- `docs/decisions/0049-escalation-by-verification.md`: "4. Merge, never replace", rules 1, 2 and 7.
- `api/app/core/contracts/page_states.py` and `docs/plans/pipeline-v4-briefs/P2s.md` (the contract you build on), `contracts/reading.py`, `contracts/facts.py`.
- `api/app/features/reader/router.py` (pages, facts, verify, progress), `focus_routes.py` (piles), `web/src/capabilities/reader/Reader.tsx`, `PageStrip.tsx`, `FactList.tsx`, `FactCard.tsx`, `Piles.tsx`, `CouldntRead.tsx`.
- `docs/spec/glossary.md`, `docs/spec/permissions.md`, and the `add-migration`, `add-endpoint` and `add-screen` skills.

## Files you may change
- `supabase/migrations/0244_reader_page_reviews.sql`, `0245_*` if you need a second; (F) `9026_foundation_purge_order_page_reviews.sql`. Use these numbers only.
- `api/app/features/reader/**`, `web/src/capabilities/reader/**`, the reader's i18n strings
- (F) New `api/app/core/contracts/page_reviews.py`; `contracts/case_tables.py`
- `openapi.json` and the generated web client (`make api-client`)
- `docs/spec/` (glossary, permissions, data-dictionary, behaviour-index, state-machines), `docs/architecture.md` sections 4 and 5 and `docs/slices/B-*.md`, for what you add
- New tests named `test_reader_page_reviews*.py`, `test_foundation_page_reviews*.py`, and new web tests beside the components

Every other path is off limits, the pipeline and report features above all.

## Build
**Step 1 first, in its own commits, and push it at once: the report package starts from it.**
1. Append-only event tables, each with case, page, person, time, and the processing revision at that moment:
   - `app.late_fact_acknowledgements`: fact IDs and a hash of the page's result set (fact IDs and versions);
   - `app.fact_resolutions`: fact, item (`incomplete`, `conflict`, `possible_duplicate`), field where there is one, choice (`keep_first`, `keep_other`, `both_stand`, `same_record`, `complete_as_is`) and the word IDs chosen. Word IDs, never values;
   - `app.region_dispositions`: region and one of `fact_extracted`, `no_fact`, `illegible`, `duplicate_or_struck`, `unresolved_disclosed`;
   - `app.own_eyes_checks`: SHA-256 of the source page image (worked out by the server, never sent by the browser), scope (`page` or a region ID), outcome (`legible`, `partly_legible`, `illegible`, `no_relevant_information`), fact and region IDs, and the limitation in the expert's words, sealed as the other patient text is.
   Then `contracts/page_reviews.py`: `page_reviews(conn, case_id) -> list[PageReview]`, one entry per page with any event or open item: page ID, late facts waiting, whether the acknowledgement is current, open conflicts, duplicates and incomplete facts, region dispositions, and own-eyes checks (person, time, scope, outcome, limitation still sealed). An acknowledgement is current only while the result-set hash still matches.
2. Endpoints, each with `require_case_access` and the CSRF and audit conventions of the routes beside them: acknowledge late facts; settle a fact; settle a region; record an own-eyes check. Each returns 423 until the person has read the page (an own-eyes check also needs the read). Each carries the revision or hash the person was looking at, and returns 409 if it has changed. Settling clears the item through `resolve_fact` in the same transaction, so the database rule accepts it. A possible duplicate is settled for both facts at once.
3. Who may do it: verifying is the named expert's, plus roles in `verification_duties`; acknowledging and settling follow that same rule. Anyone who can read the page may record an own-eyes check; the response and the contract say whether it was the named expert's.
4. A fact with an open item still appears, with every provenance, and cannot be verified. Its card says why and offers the choice. Never choose for the expert.
5. Show states in the exact words of ADR 0050: "Waiting to be processed", "Text found; facts still to come", "Could not be processed automatically. Please check this page yourself", "New information found since you read this page. Please check it before using it", "Parts of this page to check yourself", "Page image checked by you". `extracted` and `checked` show nothing extra. The failure reason never reaches the expert.
6. Counts: "Pages you've read: 1,240 of 4,000", "Pages processed: 3,900 of 4,000", "Facts found on 980 pages". Pages in the piles that are not sorted yet sit in an "Unsorted" pile. There is no "preparing" screen once a page exists. The browser refreshes states at the interval the reader already uses for polling, and stops when processing is complete.
7. A page that is `cut` or `words_available` can be opened, turned and marked as read like any other.

## Tests to write first
`test_late_facts_cannot_be_verified_until_acknowledged`; `test_a_later_change_to_the_page_ends_the_acknowledgement`; `test_acknowledging_an_old_result_set_is_409`; `test_every_action_is_locked_until_the_page_is_read` (423, each route); `test_someone_outside_the_case_gets_404_and_the_wrong_role_403`; `test_a_conflict_shows_both_provenances_and_settling_makes_it_citable`; `test_settling_a_duplicate_settles_both_facts`; `test_each_region_disposition_is_recorded_once_and_a_change_is_a_new_event`; `test_own_eyes_hash_is_the_servers`; `test_own_eyes_makes_no_citable_fact`; `test_a_delegates_own_eyes_check_is_marked_as_not_the_named_experts`; `test_events_cannot_be_changed_or_deleted`; `test_deleting_a_case_removes_every_event`; `test_nothing_changes_with_the_flag_off`. Web: each phrase in its state; the counts; the Unsorted pile; a 409 reloads the page and says so; keyboard use and the accessibility checks.

## Acceptance check
Blind read, access, row-level security and purge guards pass. Web tests, the accessibility checks (WCAG AA, buttons at least 52px, body text at least 17px) and `make check-spec` pass. `make api-client` leaves no difference. If you have no local database, still write the database tests and say that they were not run.

## AGENTS.md rules that matter most here
1 (no opinion from AI; the limitation is the expert's own words), 2 (provenance), 3 (blind read enforced by the server), 4 (no product logic in the browser), 6 (no patient text in logs), 9 (access and row-level security), 11 (every string an i18n key).

## Rules for this session

- Work only on the branch named above. Create it from `origin/build/pipeline-v4`, not `main`. Use the `tdd-feature` skill.
- **Test first.** Write the tests, run them and see them fail for the right reason, and commit as `test(reader): …`. Then write the smallest code that passes and commit as `feat(reader): …`. Never edit a test to make it pass. If a test looks wrong, stop and say why in the PR.
- Test against recorded answers, never a live model call. Do not run `make eval`, and never pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322.
- Keep to the file list. If another file must change, do not change it: say so in the PR.
- Commit small and push. Open the PR against `build/pipeline-v4` as a **draft** and leave it a draft: the full suite runs once at the end. So run the unit tests for your files, `tests/guards`, `make lint` and `make check-spec` yourself and give each result. Say plainly which tests you could not run (for example, no local database).
- Copy `docs/spec/reviewer-checklist.md` into the PR and tick it. Do not merge. Finish by reporting the PR number.
- Never report a number you did not measure.
