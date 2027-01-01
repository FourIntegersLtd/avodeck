# P2a fixes: review findings on PR #494

Branch `slice/a-streaming` (existing; PR #494, leave it a draft). First merge the newest `origin/build/pipeline-v4` (it has the final P2s, #493, with its lock triggers, and P0a to P1g).
Read `P2a.md` in this folder for the goal, the paths and the session rules; they all still apply. Paths also allowed here: `docs/architecture.md` section 4 (the new columns only), `docs/spec/state-machines.md`, `api/app/features/pipeline/service.py`, and one new shared module in `api/app/features/pipeline/`.

Order of work: write failing tests for items 1 to 13 and commit them as `test(pipeline): …`; then fix and commit as `feat(pipeline): …` or `fix(pipeline): …`. Once a test is committed red, do not change it to make code pass. `ingest` is `api/app/features/pipeline/ingest.py`.

## Blocking

1. **A file altered after numbering crashes every attempt** (`ingest` `_unopened`, about line 621). It calls `add_pages(…, 0)`, and the 0074 trigger refuses because the page count is already set. For a numbered document set only `unreadable_reason` and `split_at`; its reserved numbers are never reused.
2. **The bundle page limit can be passed** (`ingest`, about 424). `last_page_no` counts rows, but numbering only reserves. Count reserved pages too, under the same lock: two 3,000-page files against a limit of 4,000 must not both pass.
3. **Redrawing one page changes the case's state** (`ingest`, about 535). Open the case only when pages are new, never move `processing_state` backwards, and never set it on a case processed before the flag.
4. **Turning the flag off part-way duplicates pages** (`repo.add_pages`, `service.py` about 464). A document with `first_page_no` set, and a record left unscanned for this path, must always finish through the one pass whatever the flag says. Add a unique index on `app.pages (document_id, source_page_index)` only if every existing writer already keeps it true: check, say what you found, and build it in migration 0172 under its lock timeout. If any writer breaks it, leave the index out and say so.

## Also fix

5. **Stop ends as done.** Raise the same `ProcessingPaused("cancelled")` as the old path, and check for Stop during scanning and numbering too. A stopped case resumes and finishes.
6. **Memory is under-counted.** Charge the real peak: the chunks, the joined copy and the parser's memory file must not coexist uncounted. Stream into the memory file. A file over the limit is never held whole. A file with no `scanned_size` is charged its stored size, not 0. After a digest mismatch on a re-read, drop the held bytes and give the budget back.
7. **A second scan that finds a virus is recorded only as altered.** Treat infected and over-limits on the re-scan exactly as on the first scan: `clean` false, the signature, the audit row, no page visible from then on.
8. **Member files:** derive the path from `uuid5(document id, member number)` and upload before the transaction, so a crash leaves nothing unrecorded and a retry writes the same object.
9. **A page that failed to draw and later redraws** goes from `failed` back to `cut` with its image, if `state-machines.md` allows it; if it does not, add that one transition there.
10. **Unsupported attachments** must not be recorded or worded as blocked for safety. Give them their own reason and keep today's wording and export behaviour for them.
11. **The clock** for first and last page starts at the start of the stage, before scanning. After a restart keep the first page's original time.
12. **Scanning runs outside `_SPLITS`,** so one case never waits for another's scan. `_SPLITS` also fails with "bound to a different event loop" in `test_only_one_split_runs_at_a_time` when the new tests run first in the same process: make the limit belong to the running loop, without changing that test.
13. **Every file refused:** if no file can be opened, the case does not stay in `security_check`. Follow `state-machines.md` for what the old path does.

## Tests to correct (setup only, allowed in this session, no assertion weakened)

14. `zipped()` uses `zipfile.ZIP_DEFLATED`.
15. `COLUMNS` in `test_pipeline_stage_timings.py` gains `first_page_ms` and `last_page_ms`; nothing else in that file changes.
16. `test_nothing_is_written_to_disk` is skipped where `os.memfd_create` does not exist, and its docstring says it does not see sandbox children. Add a check that the child path receives the memory file, not a scratch path.
17. `draw(page_pdf)` stub takes `rotation`; then remove the `args` special case in `ingest`.
18. `test_numbers_do_not_depend_on_which_window_finishes_first`: hold window 1 on an event that window 2 sets; no sleep.
19. `test_a_job_killed…`: compare page ids, numbers and hashes with an unbroken run.
20. `test_a_file_over_the_memory_limit…`: also assert the peak stays within the limit.

## Missing tests

21. The second read asks storage for the pinned version (a fake with versions). Two jobs sharing one budget never pass it, and the number of windows in memory is bounded.

## Tidy

22. `stored_chunks`, `Altered`, `PART_OBJECT`, the timed-out-cut fallback, the upload budget, sealing and `bounded()` exist twice. Move each to one shared module that both paths import, with no behaviour change on the old path. Drop `storage.get(version=)` if nothing calls it; make `scanned_sha256` in `add_part` one boolean.
23. mypy: `os.MFD_CLOEXEC` and `os.memfd_create` fail type checking on a Mac (`core/sandbox.py`). Use a form that passes on both, such as a `sys.platform` check.
24. Documents: the five new columns in architecture section 4; `state-machines.md` line on `unreadable_reason` (it can now be set after numbering) and failure rows F150 to F152 to match items 1, 7 and 9.

## Done when

Everything above is fixed or answered in the PR body; with the flag off behaviour is unchanged; `tests/guards`, all `test_pipeline_*`, `test_foundation_*`, ruff, mypy and `check_spec.py` pass with no failure; the PR body is rewritten to match; the PR stays a draft against `build/pipeline-v4`.
