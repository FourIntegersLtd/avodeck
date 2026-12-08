# Slice D (understand): pending

## Open
- [ ] 2026-10-18 Real bge-reranker for T-11 is foundation's (core/ai); D uses a Reranker Protocol with an identity implementation (checked 2026-10-18: cloud: IdentityReranker only (understand/links.py:21))

- [ ] 2026-10-18 Eval acceptance rows (p118 as-seen, ferritin p402, referral p117/p2, out-of-hours p111) not run: no cloud accounts; make eval pending (checked 2026-10-18: cloud)

## Done
- [x] 2026-10-18 (raised 2026-10-18) Waiting on foundation PR #16 slice/0-understand-prereqs (cherry-picked under D) (lane kinds, check params, guideline versions, own_record sources, D actions, app.set_fact_availability) — D stacks on it (landed via PR #20; 3a5a0ee, d6784a1)
- [x] 2026-10-18 (raised 2026-10-18) Waiting on A PR #15 (availability evidence + contract): its commits are cherry-picked under D; drop them on rebase once merged (landed via PR #20; core/contracts/availability.py, 0114)
- [x] 2026-10-18 (raised 2026-10-18) B's api/tests/fixtures/stub_facts.py not on main; D uses a stand-in, switch after rebase (api/tests/fixtures/stub_facts.py)
- [x] 2026-10-18 (raised 2026-10-18) Guideline change notice (case_guideline_versions written + notice on screen) not built yet (327a370, f680195)
- [x] 2026-10-18 (raised 2026-10-18) Foundation sign-offs: case_tables.py registration, public pack table accessor, confirmed-questions contract, guideline-from-pack decision (cross-slice.md) (ADR 0016; 463dcc0 uses contracts; case_tables.py approved)

- 2026-10-18 0400 tables + routes (timeline, fact-links, as seen, availability, notes, guidance, findings, checks, comments); 0499 purge order; Today item understand_things_to_look_at; docs rows.

- 2026-10-18 rerun_checks done: availability written via set_fact_availability, checks + T-13a, findings kept/gone, check_runs (jobs.py, services.py).
- 2026-10-18 suggest_links done: top-k per confirmed question, T-11, suggestions only, never overwrites a link.

- 2026-10-18 D: PR #18 opened (stacked on #16, #15). Left: guideline-change notice, eval rows, window_days UI, as-seen date picker, board visual check, deferred.md entries.

## 2026-10-18 integration (integrate/bde-fixes)
- [x] Private notes author + named expert only; timeline checked = verified + edited; label_spans on every rule; decided findings kept ("No longer found") + unique index; removed question marks links stale (0401)
- [x] case_guideline_versions written, changed-guidance notice; screen 13 link review; role gating on allowed_actions; window_days; as-seen date picker
- [x] Uses document_words / case_names / confirmed_questions contracts; confirmed_links now drops links whose fact is no longer checked (a9cc9f2)
- [x] Evals key ooh_reached_gp → ooh_reached_clinician + test (7f6a6db, fdcc5eb)
- [ ] Dates of birth: seam returns none until something stores them (deferred row) (checked 2026-10-18: deferred row; case_names.py has no birth dates)
- [ ] Founder: confirm guideline dates (two "founder: confirm dates" lines); real reranker; Playwright not run; make eval needs cloud (checked 2026-10-18: founder dates and reranker still open; web/e2e/understand/screens.spec.ts exists, not run by this check)

## 2026-10-22 date marks (branch slice/d-date-marks)
- Event gains date_basis and first_word_n; board shows a check-the-date mark for printed_century and line_above; unplaced list sorts by page then word order. Client regenerated. Not pushed.
- Pre-existing mypy errors in tests/http/test_understand_board_data.py:59 (untouched).
