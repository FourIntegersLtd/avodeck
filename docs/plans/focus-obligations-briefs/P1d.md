# P1d. The report check built on obligations

Branch `slice/f-obligations-check`, created from `origin/slice/0-obligations-contract` (P1c, which may still be in review). Act as report-owner (`.claude/agents/report-owner.md`).

## Goal
With `FOCUS_OBLIGATIONS` on, the final check blocks signing while any page still has to be read by the named expert, and never mistakes "we have not finished working it out" for "nothing to read".

## Read first
- `docs/plans/focus-obligations-build.md`: "Settled before dispatch" and "P1d".
- `docs/focus-filter-ninth-review.md`: 2.5, 4.3, and 7.4 rows (s) and (t). `docs/focus-filter-seventh-review.md`: C.3.
- `api/app/core/contracts/review_obligations.py` on your branch: the open-obligation query and the ledger state. Use them; write no SQL against those tables.
- `api/app/features/report/checks.py` (`_all_pages_read`, `_review_scope_stated`, `_core_read_in_full`, and how a check is registered and given a code), `routes_final_check.py`, `web/src/capabilities/report/FinalCheck.tsx`.

## Know this before you start
- `focus_obligations_on()` is in `api/app/core/config.py`. Default off. With it off, every check result and every screen is as it is today.
- Flag on and reconciled: both the new check and today's coverage check run where both apply, and the stricter wins. Nothing that blocks today stops blocking.
- Flag on and not reconciled: today's check decides, and the screen shows "Still checking the pages" in place of the new check. An empty obligations table or a missing ledger row is "not reconciled".
- Before signing, the result shows page numbers and a count only. Never the issue, origin or grade of a page the expert has not read.
- The check is asked again when the report is signed, not only when it is displayed. Find where the sign route re-runs the checks and prove the new one is included.
- A final check result can be stored and go stale. A new obligation, a read, or a reconciliation after it was stored must make it stale: see `test_report_final_check_stale.py`.
- If a checks list is fixed in a pack or a migration, say so in the PR before you change one. Your migration number, only if one is needed, is `0630`.

## Files you may change
- `api/app/features/report/{checks,scope_unread,routes_final_check}.py`, and another report file only if registering a check needs it
- new `api/tests/http/test_report_obligations*.py`, `api/tests/repository/test_report_obligations*.py`; existing report tests only to add cases
- `web/src/capabilities/report/FinalCheck.tsx`, the report's words, and new tests beside them
- generated: `openapi.json`, `web/src/foundation/platform-client/schema.ts`, if the response changes
- `docs/spec/glossary.md`, `docs/spec/behaviour-index.md`, `docs/spec/failure-modes.md`, `docs/architecture.md` section 10: only the rows this changes

## Build
1. **Check.** Fails with one place to fix for each page that has an open obligation, pages counted once however many obligations they have. Passes when none is open.
2. **Not reconciled.** Its own result code, which the screen turns into "Still checking the pages". It never counts as a pass of the new check.
3. **Screen.** The count, the page numbers as links to the reader, and the waiting message. Plain words from the glossary, each an i18n key.

## Tests to write first
Ninth review 7.4 rows (s) and (t), one test for each clause, plus: flag off gives today's results unchanged; the new check passes but today's fails, so signing is blocked; today's passes but the new one fails, so signing is blocked; two obligations on one page count once; signing with an open obligation is refused by the server; the response for an unread page holds no origin, issue or grade.

## Acceptance check
Ninth review 4.3 holds. `make test-slice S=report` and `S=reader`, `make test-core`, the guards, `make lint` and `make check-spec` pass.

## AGENTS.md rules that matter most here
3, 4, 6, 8, 9, 11.

## Rules for this session
- Work only on the branch named above. Use the `tdd-feature` skill, and `add-migration` if you write one.
- **Test first.** Write the tests, run them, see them fail for the right reason, commit as `test(report): …`. Then the smallest code that passes, as `feat(report): …`. Never edit a test to make it pass. If a test looks wrong, say why in the PR.
- Recorded or hand-made answers only. Never run `make eval` or pass `--confirm-paid`.
- Never read `.env` files or secrets, commit `supabase/config.toml`, force push, or run tests against ports 55322 or 56322. Start Supabase from a scratch copy of `supabase/` whose ports you have changed, then follow `scripts/local_api_env.sh`.
- Other packages are being built at the same time. Before you open the PR, and again if the build branch moves, merge `origin/build/focus-obligations` into your branch and rerun the checks. Never rebase a pushed branch.
- Run long checks in the foreground. Do not end your turn while a check is running or before the PR is open.
- Do not merge. Push, open a PR to `build/focus-obligations` with `docs/spec/reviewer-checklist.md` copied in and ticked, and report its number. A separate review session reviews and merges it.
- If something cannot be done as written, do the rest and say exactly what is missing in the PR. Never report a number you did not measure.
