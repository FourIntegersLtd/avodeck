# P2e, first round of review findings (`slice/a-page-events`, no PR yet)

Goal, paths and session rules: `P2e.md`. Fix these; do not weaken any test. Every behaviour item starts with a failing
test in a `test(pipeline):` commit. Files are in `api/app/features/pipeline/` unless said otherwise.
P2a is merged into `origin/build/pipeline-v4`, and its branch is deleted. Start by merging the newest
`origin/build/pipeline-v4` and `origin/slice/a-lane-wiring`, and again before you finish.
When merging: P1f and P2e both lock the revisions at the same place in `service._read_words` and both edit
`lane_extract.store`. Use one condition (`before or lanes enabled or progressive`), and keep P1f's region write and
P2e's `finish` in the same savepoint.

1. **Blocking.** `progressive.py:155,161`: the page-order gate opens when reading or splitting *fails*, because
   `.done()` is also true after an exception. If page 1 pauses at OCR and page 3 is its copy, page 3 is compared without
   page 1 and sent to the model, and the copy is never found. Open the gate only when the task ended without an
   exception; otherwise start no more extraction and raise.
2. **Blocking.** `progressive.py:28-31,201-203`: `ready` is not withdrawn when pages are read again. `read_again` and
   `read_typed_again` clear the words but leave the page `checked` or `failed`, so the case stays `ready` while it is
   re-read. Count pages waiting for a picture or words as unfinished, and leave `ready` before the work starts.
   Keep to the state changes in `docs/spec/state-machines.md` and the database guard.
3. **Blocking.** `progressive.py:54`: a copy stays `failed` after its original is retried successfully, so signing stays
   blocked. Re-evaluate copies whose state differs from their original's.
4. **Blocking. Missing from the brief:** state-machines, data-dictionary (with 0174's `pages.extract_job` and
   `extract_claimed_at`), failure-modes and behaviour-index rows; item 9's timing (first `cut` to last `checked`); the
   acceptance test that flag on stores the same facts as flag off.
5. The latest printed date in the tail (the brief's item 3) is not built (`progressive.py:196-229`). Build it.
6. `progressive.py:218`: after an extraction pause such as `cost_guard`, the final gather lets the reader send every
   remaining page to OCR. Let it finish only the pages in flight.
7. `service.py:2068` (`_sort_again`) extracts without `claim_pages`, and the 15-minute claim is never renewed: two cases
   sharing a bundle could pay for a page twice. Claim there too, and renew during long rounds.
8. `service.py:1467-1474`: the one-call path records a full-manifest revision for every page under the write lock.
   Record once per round of pages.
9. `lane_extract.py:813`: `finish` runs after the page's savepoint closes. Move it inside.
10. Check, with a test, that a page with words but no model answer and no lane report is never marked `checked`
    (`_Page.unread`, `lane_extract.py:151`), and that the API and worker roles can use the two new columns as needed.
11. Names: `_settle` -> `_follow_states`, `_unfinished` -> `_page_pending`, `reopen_pages` -> `_reopen_claimed`. Remove
    the needless `hasattr` in `test_pipeline_progressive.py:61` (set-up only).

Open a **draft** PR from `slice/a-page-events` to `build/pipeline-v4` with the ticked reviewer checklist, listing any
test you changed and why. Run all `tests/*/test_pipeline_*.py`, `tests/guards`, ruff, mypy and check_spec.
