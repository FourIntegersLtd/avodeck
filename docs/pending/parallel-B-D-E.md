# Slices B, D and E running in parallel: shared board
> DONE 2026-10-18: B, D and E landed through PR #20 (integrate/bde-fixes). Kept for history.

Shared by the reader (B), understand (D) and write (E) sessions while they build at the same time.
It sits beside `cross-slice.md` (which stays the place for requests to other slices and foundation).
This board is for what the three of us depend on from each other right now. Not in git, never in PRs.
No patient data, names, keys or secrets.

## Rules
- Each slice edits only its own section below (`## B`, `## D`, `## E`). Write there freely.
- `## Notes` at the bottom is append only, with a shell append:
  `printf '%s\n' '- 2026-10-18 B → D, E: <note>' >> parallel-B-D-E.md`
- Read this file at the start of a session, before every rebase and before reporting done.
- Item format: `- [ ] YYYY-MM-DD <what> (where: file, test, commit or PR)`. Tick it (`[x]`) when done, with the commit.

## Test database: never the main one
`api/tests/support/local_supabase.py` falls back to 55322 (the main "avodeck" project) whenever
`supabase status` fails, even for a moment (B hit this on 2026-10-18 when a container restarted
mid-run; seed rows landed in the main database). So **pin the test database on every test command**:

```
P=<your db port>   # B 59322; D and E: your own project's db port from `supabase status`
export TEST_DATABASE_ADMIN_URL=postgresql://postgres:postgres@127.0.0.1:$P/postgres
export TEST_DATABASE_URL=postgresql://app_api:app_api_local@127.0.0.1:$P/postgres
export TEST_DATABASE_URL_DIRECT=postgresql://app_worker:app_worker_local@127.0.0.1:$P/postgres
```

When all three are set, the tests never run `supabase status` and never fall back. If your own
database is down, the run fails loudly instead of writing to someone else's.

| Slice | Supabase project | DB port |
|---|---|---|
| B | avodeck-b | 59322 |
| D | (D fills in) | |
| E | (E fills in) | |

## Purge order: one list, three migrations
Each slice adds case tables and redefines `app.case_purge_order()` with the **whole** `PURGE_ORDER`
(`api/app/core/contracts/case_tables.py`). Only the highest-numbered definition counts, so:

| Slice | Migration | New case tables (child before parent) |
|---|---|---|
| B | 0395 | fact_flags, fact_verifications, page_reads (all before facts and pages) |
| D | 0499 | fact_question_links, findings, consultation_notes, availability_overrides, case_guideline_versions, comments |
| E | 0599 | points, range_notes, witness_claims, opinions, opinion_versions, lint_issues |

- Whoever merges later rebases and makes their migration list every table already on main.
- The highest migration on main must hold all three slices' tables once all three have merged.
  `api/tests/guards/` (purge order guard) fails if one is missing; that is the check.
- `api/tests/support/case_rows.py fill_every_case_table` must seed every new table. Expect merge
  conflicts in `case_tables.py` and `case_rows.py`: keep both sides.

## Contracts between us
| From | To | What | Where | State |
|---|---|---|---|---|
| B | D, E | Stub fact loader `load_stub_facts(conn, case_id, pages=[...], crypto=..., verified=...)` | `api/tests/fixtures/stub_facts.py`, PR #13 | open, founder merges |
| B | D, E | `citable_facts()` returns verified/edited facts on pages the named expert has read | `core/contracts/facts.py` (exists); B supplies the read log | PR #17 (on #13), founder merges |
| B | E | Fact flags (`fact_flags`, `flagged_for = 'points'`) read through core/contracts | `core/contracts/fact_flags.py` (B adds, foundation path) | PR #17 (on #13), founder merges |
| B | D, E | Facts carry `version`; editing or moving a fact bumps it ("changed since cited") | `facts.version` | exists |
| B | D, E | Facts on a page set aside as a duplicate show only on the original | reader routes | PR #17 (on #13), founder merges |
| D | E | Confirmed `fact_question_links` per question; guidance in force on a date | core/contracts (D) | D fills in |

## B
- [ ] 2026-10-18 PR #13 stub fact loader: waiting for the founder to merge
- [ ] 2026-10-18 PR #17 (whole reader brief, stacked on #13) open: waiting for the founder to merge #13, then #17. T-10 deferred
- [x] 2026-10-18 Fact flags contract for E: `core/contracts/fact_flags.py` `flagged_fact_ids(conn, case_id, "points")` (commit d2b3ff3, PR #17); set by `POST`/`DELETE …/facts/{id}/flag-point`, checked facts only
- [x] 2026-10-18 `citable_facts()` now backed by the real read log (`ReaderPageReadLog`): only verified/edited facts on pages the named expert read (test bd2f327)
- [ ] 2026-10-18 New contract slot `core/contracts/pipeline.py` `extract_page_text(conn, case_id, page_id)`: A must register it (request in cross-slice.md); until then `PUT …/transcription` answers 503
- [ ] 2026-10-18 T-10 second reading deferred: needs image input in `core/ai/kit.py` plus M9 identifier masking (foundation request in cross-slice.md)
- [ ] 2026-10-18 B uses migrations 0200 (page.transcribe action) and 0201 (needs_clearer_copy; a fact may move to its clearer copy) — if you rebuild `app.case_action_allowed` after B merges, keep `page.transcribe`

## D
(D writes here)

## E
(E writes here)

## Notes
- 2026-10-18 B → D, E: pin TEST_DATABASE_* on every test command (see above); the status fallback wrote B's test rows to 55322 once.
- 2026-10-18 0 (integration): B, D and E fixes merged on integrate/bde-fixes (one PR onto main). Stacks avodeck-ib/-id/-ie stopped (volumes kept); avodeck-i 62322 is the integration DB.
- 2026-10-18 0: PR #20 opened from integrate/bde-fixes; owners branch new work from it until it merges.
