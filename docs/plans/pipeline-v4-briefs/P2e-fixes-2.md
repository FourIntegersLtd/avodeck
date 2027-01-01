# P2e second round of review findings (branch slice/a-page-events)

Reviewed at a250b00b by two reviewers. First merge the newest `origin/slice/a-lane-wiring` (this package is stacked on
it) and `origin/build/pipeline-v4`. Paths: `api/app/features/pipeline/`, `docs/spec/`, migration 0174 (not yet on main,
so edit it in place), and this package's own tests. Tests first (`test(pipeline): …`), each seen failing for the right
reason, then `fix(pipeline): …`. `P/` below is `api/app/features/pipeline/`.

One test is known to fail and is waiting for the founder: `test_facts_of_words_read_again_meanwhile_are_not_stored`
in `tests/repository/test_pipeline_lane_sixth.py`. Do not change, skip, remove or work around it.

## Must fix

1. `P/service.py:1030`, `P/progressive.py:72`: with the lanes off, a page becomes `checked` though no model saw its
   words. Its OCR failed (`store_extraction` still sets `extracted_at`), it is read again or typed out by the expert,
   and the stale `extracted_at` makes extraction skip it; the case goes `ready`, and the signing block for a failed page
   is lifted. Forget the extraction on a page's first words when progressive is on too. The test must see the model
   asked about the page again.
2. `P/progressive.py:202`, `:251`: undoing a quarantine leaves the case `ready` while the pages are extracted again:
   `process` looks for waiting pages before `reset_undone` runs. Reset first, then look. Test: undo, with extraction
   paused; the case is not `ready`.
3. `P/ingest.py:876`, `:997`, `P/repo.py:582`: a `checked` page sent to be read again whose redraw fails stays `checked`
   with no words, so the case can never be `ready`. The database refuses `checked` → `failed`, so walk it there by the
   states the contract allows (`docs/spec/state-machines.md`), under the revision lock: `failed`, `ocr_failed`. Test.
4. `P/progressive.py:182`: two cases share a bundle; A's job holds the pages, so B's retry skips them, ends, and nothing
   ever queues B again. Wait for the claims to clear as `_extract_as_ready` does, or queue B again. Test that B reaches
   `ready` after the release.
5. `P/progressive.py:203-245`: the wait for another job's claim must notice Stop. Test.
6. `P/progressive.py:52`, `:256`: when A reads a shared page again, its sibling B still says `ready`. Every case of the
   bundle that was `ready` leaves it. Each case is changed under row-level security as the worker already does; no case
   may learn anything about the other. Test.

## Tests to make stricter (you may change these three, in a `test(pipeline):` commit; assertions may only get stronger)

7. `test_pipeline_progressive_fixes.py:143`: every page prints 12 Mar 2021, so "the latest date" is not proven. Give a
   page that is not the first a later date, and assert that date.
8. `test_pipeline_progressive_fixes.py:154-179`: `len(started) < 12` proves little and leans on `sleep(1)`. With two at
   once, assert at most 3 started.
9. `test_pipeline_progressive.py:54`: `"paused" in statuses` is loose. Also assert the bundle job's own status, or that
   the case is not `ready`. In the same file's retry test, keep what it asserts and add the recovery from item 4.

## Tidy (refactor commit)

10. Say each condition once: `lane_extract.py:776,880,922` (a `failed` property on `_Page`), `progressive.py:40,185,243`
    (`needs_extraction` on `repo.StreamPage`), and drop the redundant `page.has_words and` at `:41`.
11. `stream_pages` reads the whole bundle several times a round and every 0.2 s. `:175` and `:281` need only an
    `exists`. Measure a round on 4,000 pages and put the number in the PR.
12. 0174's `case_processing.date_anchor` is written and never read. Name its reader, or drop the column and its
    data-dictionary row.
13. Drop the left-over `raising=False` at `:191`; move `page_states_repo.py`'s worker write (`walk`) to `repo.py`.
14. In the PR, say that with lanes on and progressive off an unanswered page is now stored as failed.

Checks: ruff, mypy, check_spec, `tests/guards`, every `test_pipeline_*` and `test_reader_*`. Open the draft PR (base
`build/pipeline-v4`) if there is none.
