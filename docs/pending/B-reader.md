# Slice B (reader): pending

## Open

- [ ] 2026-10-18 Pin TEST_DATABASE_* to 59322 on every run (fallback hit 55322 once; seed rows only) — parallel-B-D-E.md (checked 2026-10-18: api/tests/support/local_supabase.py still falls back to 55322 when supabase status fails)

## Done
- [x] 2026-10-18 (raised 2026-10-18) PR 1 open: #13 stub fact loader (founder merges) (landed via PR #20; api/tests/fixtures/stub_facts.py)
- [x] 2026-10-18 (raised 2026-10-18) PR 2: whole brief (blind read, page_reads, fact_verifications, transcription, T-10, S09, S10) (landed via PR #20; T-10 and S10 dictation still deferred)
- [x] 2026-10-18 (raised 2026-10-18) (cross-slice H → B) page-read log and methodology log through core/contracts for H's export (core/contracts/reading.py page_read_log; close/jobs.py:329)
- [x] 2026-10-18 (raised 2026-10-18) (cross-slice A → B) hide facts on pages set aside as duplicates from the reader (b1a709c)
- [x] 2026-10-18 (raised 2026-10-18) (cross-slice H → B) close chain-heads certificate test for page_reads and fact_verifications — api/tests/repository/test_close_jobs.py:410 (api/tests/repository/test_close_jobs.py:412, test_reader_logs.py)
- [x] 2026-10-18 (raised 2026-10-18) Purge-order migration is 0395 (0390 taken by C); later slices redefining it must keep B's tables (0206_reader_purge_order.sql; 0599 holds B tables b96b762)
- [x] 2026-10-18 (raised 2026-10-18) Fact flags contract for E (E → B in cross-slice.md) — core/contracts/fact_flags.py (core/contracts/fact_flags.py, 155cfe6)

## 2026-10-18 integration (branch integrate/bde-fixes, one PR onto main replaces #13/#17 merge order)
- [x] Re-read work carried over (d4120f9); 0395 renamed 0206 (83427aa); 0207 `remapped` verification rows, null person allowed
- [x] J/Next stop at the last page; edit updates fields/event_date/bbox and logs true old/new; Change/Not right only on suggested (Correct allowed on a recheck-flagged checked fact)
- [x] Re-map uses provenance `supported()`; `flagged` = points only + `needs_recheck`; verify clears recheck; typed-text bbox null
- [x] Expert-typed page text sealed (foundation 0025, `reader/repo.save_transcription`)
- [ ] Deferred rows: F14 warning on rejecting a cited fact, page-read CSV export (H), S10 dictation, T-10 (image input) (checked 2026-10-18: page-read CSV done by H (close/jobs.py:329); F14 warning, S10 dictation and T-10 not found/cloud)
- [ ] Rotate / move-to-clearer-copy UI still not built (checked 2026-10-18: only testData.ts mentions rotation in web/src/capabilities/reader; no UI found)
- [x] 2026-10-18 Review fix (0f082ea, 0208): confirming a "Please check" fact re-runs provenance on its cited words (422 if gone); changing it needs new word_ids and makes it edited (facts_guard verified → edited, API limits it to recheck)
- [x] 2026-10-18 (raised 2026-10-18) Reader screen has no word picker, so a "Please check" fact whose words are gone can only be marked Not right on screen; add a word picker for Change (e10cf1a: GET /pages/{n}/words)
- [x] 2026-10-18 (raised 2026-10-18) Review (medium): edit `fields` are stored unchecked (any keys, any values): validate keys/types against pack fact_kinds fields. Existing test test_a_change_of_detail… sends key "note", which the pack lacks: change that test in a red commit first (e10cf1a, test 0d84573)
- [x] 2026-10-18 (raised 2026-10-18) Review (medium): slice A writes fact_verifications through `reader.repo.log_remaps` and B imports `pipeline.extract.box`: move both behind core/contracts (like flag_for_recheck) (log_remaps now core/contracts/fact_verifications.py:17; f1a7481 boundary guard)

## 2026-10-23 stuck-traps fixes (merged to local main, not pushed)
- Correct misread words (0209), edit checked facts (0210), review follow-ups (0211): stale corrections on re-OCR, quarantine purge, supersede re-check, served guard on correction/reject, anchor rule, correction_id in history.
- CouldntRead prefilled; Move to clearer copy; kindWord/fieldWord.
- [ ] Cloud DB: 0209-0211 not applied yet (ask founder).
- [ ] Founder decision: cap correction length vs replaced words? (any value possible via one-word correction; relies on "Read by you" + history)
