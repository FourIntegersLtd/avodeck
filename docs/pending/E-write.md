# Slice E (write): pending

## Open
- [ ] 2026-10-18 Staging definition of done (all four synthetic questions cited on staging) needs cloud accounts (checked 2026-10-18: cloud)
- [ ] 2026-10-18 Workspace guidance date is `?on=` or the latest event date among the chips; revisit when D's links name the consultation. (checked 2026-10-18: not changed)
- [ ] 2026-10-18 T-15a lint runs synchronously in the request (architecture 5: real time, <2 s); its words are located by code in the sentence; note in PR (checked 2026-10-18: left as a PR note)


## Done
- [x] 2026-10-18 (raised 2026-10-18) Waiting on foundation PR slice/0-write-prereqs (pack keys point_sides, opinion_views, loaded_language, range_note_prompt; prompt_context T-14a..T-15a; CasePack fields; job kinds) — E stacks on it (landed via PR #20; packs point_sides, 61dffcc)
- [x] 2026-10-18 (raised 2026-10-18) B's api/tests/fixtures/stub_facts.py (slice/B-stub-facts) not on main; E uses a local stand-in, switch after rebase (api/tests/fixtures/stub_facts.py)
- [x] 2026-10-18 (raised 2026-10-18) B fact_flags and D fact_question_links / guidance in force: E codes against Protocols in features/write/ports.py until contracts land (wired from_env 1312dce, ports.py)
- [x] 2026-10-18 (raised 2026-10-18) Purge order 0599 must keep A, B (0395), C, D (0499), H tables on rebase (b96b762)
- [x] 2026-10-18 (raised 2026-10-18) T-14c: word_ids are found by code from the model's exact quote (not taken from the model); note in PR. Statement words read from A's ocr_words via StatementWords port until A offers a contract (ports.py:28,168 uses core/contracts/document_words)
- [x] 2026-10-18 (raised 2026-10-18) GuidanceInForce stand-in returns none; when D's PR #16 lands, switch the adapter to pack.guidelines() (D's decision: overlay pack, not a DB table) (ports.py:137 pack.guidelines())

- 2026-10-18: PR #19 opened (depends on #14). Left: canvas-board visual check (brief line 61); switch GuidanceInForce to pack.guidelines() after #16; switch FactFlags/QuestionLinks ports when B/D land.

## 2026-10-18 integration (integrate/bde-fixes)
- [x] from_env wires B read log + flags, D confirmed_links, pack guidance; worker jobs work without configure() (test_write_wiring.py)
- [x] Save keeps AI lint; unused_citation names the marker; client prunes/renumbers refs, no 422 retry loop; moved fact = changed since cited, save succeeds, opinion stale (computed on read)
- [x] Stale points can be kept; claim verdicts; neutral Q badge and court/judge copy via i18n; compare refuses non-statements (422 not_a_statement); 0508 append_only_log on opinion_versions
- [x] Brief says integer version; deferred row for T-14c retrieval at scale
- [ ] Playwright + axe for S14/S15; dates of birth none until stored; staging DoD needs cloud (checked 2026-10-18: Playwright S14/S15 exists (web/e2e/write/write-screens.spec.ts, user-confirmed done); dates of birth and staging DoD still open)
- [ ] 2026-10-18 Review (low): a citation already saved is never re-checked against citable_facts (only "changed since cited" shows); confirm slice F re-checks when building the report (checked 2026-10-18: waiting on slice F; citation_problems contract exists (core/contracts/citations.py:74))
- [x] 2026-10-18 (raised 2026-10-18) Review (low): 0508 append_only_log on opinion_versions blocks a question delete cascading through opinions (AV409). No route deletes questions today; decide before one does (purge path is fine) (api/tests/guards/test_write_questions_never_deleted.py, 73a764f)
