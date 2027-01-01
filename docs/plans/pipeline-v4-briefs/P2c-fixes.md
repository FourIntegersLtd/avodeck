# P2c fixes: review findings on PR #496

Branch `slice/f-page-manifest` (existing; PR #496, leave it a draft). First merge the newest `origin/build/pipeline-v4`, then the newest `origin/slice/b-page-states` (P2b is being fixed at the same time: `P2b-fixes.md`; never edit its files here, and merge it again before you finish).
Read `P2c.md` in this folder for the goal, the paths and the session rules; they all still apply. Paths also allowed here: `api/tests/support/case_rows.py`, one new read in `api/app/core/contracts/page_states.py` (item 6), and `api/app/core/contracts/provenance.py` with its tests (item 10). Migrations 0623 and 9027 are not merged, so edit them in place.

Order of work: write failing tests for items 1 to 13 and commit them as `test(report): …`; then fix and commit as `feat(report): …` or `fix(report): …`. Once a test is committed red, do not change it to make code pass.

`manifest` is `api/app/features/report/manifest.py`.

## Blocking

1. **With the flag on, a case never processed progressively can never be signed** (`manifest` about 242, `routes_sign.py` about 257). When `cases.processing_state` is null, everything behaves exactly as with the flag off: no gate, no open list, no new statement, no new comparison, in `assemble.py`, `checks.py`, `jobs.py`, `routes_final_check.py` and `routes_sign.py`. Decide it in one helper used by all of them. Correct `docs/slices/F-report.md`, which says the opposite. Test: final check, statement and signature for such a case, flag on, equal to flag off.
2. **The sealed statement can be untrue** (`manifest` about 325). A check of one region prints as a whole page checked by eye, and a page checked twice with different outcomes is listed under both. Count only checks of the whole page, and only the latest one per page for the named expert; the same for other people, said separately. Add the time to what `build_manifest` reads if it needs it.
3. **A fact cited from a `failed` page can be signed** once the page was checked by eye (`manifest` about 232). ADR 0050: such a page is disclosed and never cited. Keep cited pages apart from pages used for a picture, and add an open item for a citation on a failed page. Test with a real citation.

## Also fix

4. **The gate runs early and is not repeated.** The slow steps (pictures, signature, storage) come after it, and the revision lock does not stop a state change, a page read, or another person's own-eyes check. Rebuild the manifest just before the seal, in the sealing transaction: 409 if the hash differs or anything is open, with nothing signed and nothing stored. Two-connection test: the state goes back to `processing` between the gate and the seal.
5. **The final check can store a revision newer than its results** (`jobs.py` about 394). Read the revision before the checks gather anything, and store that number. A change during the run then makes the result out of date, which is right.
6. **One query per cited page** (`manifest` about 190). Add a bulk read of regions for many pages to the contract, and use it. The 10 and 200 page test cites many pages at both sizes.
7. **Old regions still count** (`manifest` about 189, 200, 339). A region replaced by a later run is neither open nor disclosed. Count live regions only.
8. **An assistant always sees the check as out of date** (`routes_final_check.py` about 217), because page openings are visible only to their own person. Make both new comparisons only for the named expert, as the older check does with `own`.
9. **Two different figures for "read" in one statement** (`manifest` about 322). Pages read only through an entry are counted once, in their own line.
10. **A failed page the named expert has checked by eye must not still block signing** through `all_pages_read` (ADR 0050, open question 3). For a case processed progressively, the named expert's current whole-page check stands in for typing the page in. A delegate's check does not. Nothing changes for other cases. Test with a page whose real failure columns are set, not only `state`.
11. **The reason for a refusal vanishes** (`FinalCheck.tsx` about 95, 115, 227): the automatic new check clears it. Clear it only on a check the person starts. The web test must use `current: false`.
12. **"Already put right" beside a list of open items** (`FinalCheck.tsx` about 173). Do not show that message while anything is open.
13. **Thousands of links** (`FinalCheck.tsx` about 260). Show the first 50 and the true total, as the other lists on that screen do.

## Tidy (no new tests needed)

14. Seed `report_page_manifests` in `case_rows.py` with the patch in your own PR description. The two purge guards must pass.
15. `assemble.py` builds the whole old statement and throws it away, and `manifest.py` repeats its opening and closing logic. Share one function, and skip the old branch for a progressive case. With the flag off the text stays byte for byte the same.
16. `checks.py` has three copies of "rebuild the scope and compare": make one. Build the manifest once per request where nothing can have changed, and again only for item 4.
17. `SigningItem.code` is a `Literal`, so that the web client types it. Rename `by_number_` and the `records_pages` import alias to say what they hold.
18. Tests: `test_report_page_manifest_signing.py` about 165 asserts the one expected code; about 134 waits for the ungranted lock in `pg_locks` instead of sleeping. The "never cited" test really cites. The "report code" scan covers every report module changed here, or is renamed.

## Leave as it is

Other duty roles' reads stay in the manifest and its hash: an assistant reading a page after the final check means running the check again. Say so in `F-report.md`.

## Checks before you finish

`ruff`, `mypy`, `check_spec.py`, the guards (all green this time), every report, after-serving and trial API test, all web tests, web types and lint, and the OpenAPI client regenerated. Also read `after_serving/routes_changes.py` and say in the PR whether a supplementary report is signed through this gate; if it is not, say so and do not change it. In the pull request list each item above with what you did, and say which you could not do and why.
