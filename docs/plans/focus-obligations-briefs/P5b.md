# P5b. What the report says about the AI screening

Branch `slice/f-screening-appendix`, created from `origin/build/focus-obligations` once P2c, P3b and P5a are on it, or from the stacked branch the dispatch prompt names. Act as report-owner (`.claude/agents/report-owner.md`).

## Goal
The served report says, page by page, why each page had to be read and which read satisfied it. It also lists every page the screening marked `may` that the expert did not open. Nothing the expert was once shown disappears from the record.

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P5b".
- `docs/focus-filter-sixth-review.md`: A.2, A.3 and A.5. `docs/focus-filter-seventh-review.md`: C.3.
- `docs/focus-filter-ninth-review.md`: section 2, for obligations, transfers and dispositions.
- `api/app/core/contracts/review_obligations.py` and `api/app/core/contracts/focus.py` on your base: the queries P1c, P2c and P3b left for you.
- `api/app/features/report/{assemble,scope_unread,scope_facts,words}.py`: how the review-scope lines are built and frozen into a served version.
- The accessor P5a added to `api/app/core/packs.py` for `ai_screening`.

## Know this before you start
- Read obligations and screening results only through the shared contracts. If a query you need is missing, add it to the contract as a new function, say so in the PR, and do not write that SQL in the report slice.
- `may` pages never block signing unless the pack's `requires_read` names `may`. They are disclosed, not enforced.
- The clear-share warning appears only when the pack sets a threshold and the share is above it. It never blocks and never lowers a grade. The launch packs set no threshold, so it does not appear for them.
- Before signing, the final check still shows page numbers and counts only for unread pages: never an issue, origin or grade. The issue names belong in the appendix. If the draft appendix can be seen before the expert has read those pages, show the unread `may` pages there as a count and page numbers only, and add the issue when the report is served.
- A served version is immutable (rule 8). The appendix is worked out when the report is served, and stored with that version. Serving again makes a new version.
- The appendix states facts and counts. It gives no view on whether a page mattered (rule 1).
- With `FOCUS_OBLIGATIONS` off, the report is exactly as it is today.
- Your migration number, only if one is needed, is `0631`.

## Files you may change
- `api/app/features/report/{assemble,scope_unread,scope_facts,words}.py`, and a new `api/app/features/report/screening_appendix.py` if that keeps them small
- `api/app/core/contracts/{review_obligations,focus}.py`: new functions only
- new `api/tests/{unit,http,repository}/test_report_screening*.py`; existing report tests only to add cases
- `web/src/capabilities/report/{FinalCheck.tsx,words.ts}` and tests beside them, for the sign-off lines
- generated: `openapi.json`, `web/src/foundation/platform-client/schema.ts`, if a response changes
- `docs/spec/{glossary,behaviour-index,failure-modes}.md`, `docs/architecture.md` section 10: only the rows this changes

## Build
1. **Obligation rows.** One row per obligation: page number, why it had to be read in plain words, and the read that satisfied it with its time. A page moved to a new picture or closed by a disposition says so.
2. **Unread `may` pages,** grouped by issue, with page numbers. A page under two issues appears under both and is counted once in the total.
3. **Earlier screening.** A page graded `clear` by an earlier run and not by the final one is listed as "flagged by an earlier screening, not by the final one".
4. **Clear-share warning,** in the sign-off screen and the appendix, from the run's stored share and the pack threshold.
5. **Sign-off screen.** The number of `may` pages not opened, with page numbers.
6. Every new string is an i18n key, with words from the glossary.

## Tests to write first
- a row for each obligation origin, each naming the satisfying read and its time
- a transferred obligation and a disposed one
- unread `may` pages by issue; one page under two issues; a `may` page that was read is not listed
- an earlier `clear` that the final run dropped
- share above, equal to and below the threshold, and no threshold set
- the final check response holds no issue, origin or grade for an unread page
- the appendix of a served version does not change after a later run or read
- flag off: the report and the final check are unchanged
- both fixture pack combinations

## Acceptance check
Sixth review A.2, A.3 and A.5 hold. `make test-slice S=report`, `make test-core`, the guards, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
1, 2, 3, 6, 8, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(report): …`. Then the smallest code that passes, as `feat(report): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
