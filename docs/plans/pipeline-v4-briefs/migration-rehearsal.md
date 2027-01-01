# Pipeline v4 migration rehearsal

Run on 2027-01-01 against a throwaway local Supabase (Postgres 17, CLI 2.121.0 as the deploy workflow pins it). Synthetic data only. No remote database, no model call, no migration or application code changed.

## Verdict

**The upgrade applies and `main`'s code keeps working, with three things to act on before the merge** (problems 1–3): run the duplicates query, choose a quiet time for the page-state backfill, and plan to run that backfill again.

- **Applied:** `main` = `d5e80ae3`; `build/pipeline-v4` = `ff641404` (0094, 0168–0170, 0173, 0244, 0245, 9024–9026); slice branches: 0171 and 0174 (`a-page-events`; 0171 is identical on `a-lane-wiring`), 0172 (`a-streaming`, identical on `a-page-events`), 0623 and 9027 (`f-page-manifest`).
- **Volume:** 20 cases, 40,000 pages, 2.35 million words, 196,000 facts, 6,000 jobs (queued, running, done), 20,000 AI request slots, 5 served report versions (rows only, no paragraphs). Timings were repeated at 400,000 pages (200,000 facts, no words). People, organisations and cases come from the test seeder; the bulk rows are SQL.
- **Out-of-order numbers:** handled. Without `--include-all`, `db push` refuses (`DbPushMissingRemoteError`); with it, as the workflow runs, every lower number applied after `main`'s 9023, including 0171, 0172 and 0174 pushed after 0173 and later ones.
- **Old code on the new schema:** 19,375 passed, 11 failed, 199 skipped, 43 xfailed; the 37 `serial_db` tests passed. All 11 failures pass on `main`'s schema (problem 5).
- **Down migrations:** applied newest first, the `app` schema dump is identical to the one before the upgrade (problem 7).

## Each migration

Time is the migration's transaction, which is also how long its locks are held. "Wait" is the longest any concurrent reader or writer waited while that file was pushed at 40,000 pages (normal baseline 3–30 ms). Lock names: AX = ACCESS EXCLUSIVE (blocks reads and writes), SRE = SHARE ROW EXCLUSIVE and S = SHARE (block writes). New tables are not listed.

| Migration | 40k ms | 400k ms | Locks on existing `app` tables | Wait (40k) | Verdict |
| --- | --- | --- | --- | --- | --- |
| 0094 lane slots | 14 | 20 | `ai_request_slots` AX, S | 9 ms | Safe when free; no `lock_timeout` (4) |
| 0168 stage timings | 20 | 21 | `cases` SRE | 13 ms | Safe |
| 0169 page states | 7 | 8 | `pages`, `cases` AX | 8 ms | Safe when free; can deadlock (3) |
| 0170 lane results | 47 | 54 | `facts` AX; `bundles`, `cases`, `pages`, `facts` SRE | 53 ms | Safe when free (3) |
| 0171 lane observability | 8 | 9 | `page_stage_results`, `stage_timings` AX (both new in this upgrade) | 17 ms | Safe |
| 0172 streaming ingest | 24 | 171 | `documents`, `document_scans`, `stage_timings` AX; `pages` S | 18 ms | **Fails on duplicates** (1) |
| 0173 state backfill | 1,425 | 18,166 | `pages` ROW EXCLUSIVE, plus a row lock on every page with text | **1.2 s** (page writes) | **Blocks page writes** (2) |
| 0174 page claims | 3 | 3 | `pages` AX | 22 ms | Safe |
| 0244 page reviews | 33 | 27 | `facts` AX; `cases`, `pages`, `people`, `facts`, `page_regions` SRE | 93 ms | Safe |
| 0245 hold page | 3 | 2 | none | 27 ms | Safe |
| 0623 page manifest | 23 | 20 | `final_check_runs` AX; `cases`, `report_versions` SRE | 15 ms | Safe |
| 9024 purge timings | 5 | 6 | `cases` AX | 16 ms | Safe |
| 9025 purge order | 3 | 3 | none | 16 ms | Safe |
| 9026 purge order | 3 | 2 | none | 16 ms | Safe |
| 9027 purge order | 2 | 2 | none | 17 ms | Safe |

All 15 in one push, under load:

| Pages | Push wall time | Longest page write wait | Longest other write wait |
| --- | --- | --- | --- |
| 40,000 (0172 onwards, after the stop in problem 1) | 2.8 s | 1.5 s | 0.18 s |
| 400,000 (all 15) | 20.9 s | **18.7 s** | 0.5 s |

Reads never waited more than 40 ms. The workflow's 10-minute limit is not at risk.

### The 0172 unique index

| | 40,000 pages | 400,000 pages |
| --- | --- | --- |
| Index build alone | under 24 ms (whole file) | 145–231 ms (three runs) |
| How long writes to `pages` wait | up to the file's 24 ms | up to the file's 171 ms |

`CONCURRENTLY` is not needed at these sizes (and cannot run inside the migration's transaction). With one duplicate pair, the push stops with `23505 could not create unique index "pages_document_source_page"`. 0172 rolls back whole; the files before it stay applied and the ones after it do not run.

## Problems, ranked

### 1. Duplicate pages would stop the deploy half-way (0172)

The rehearsal hit this: rows left by one of `main`'s tests (which resets `document_scans.split_at`) stopped the push. I found no application path on `main` that resets `split_at`, so production should have none unless someone reset it by hand.

**Change:** run the query at the end before the merge; it must return no rows. If it returns rows, do not merge until they are dealt with case by case: facts and reads may hang from either copy, so do not delete blindly.

### 2. The backfill blocks page writes for its whole run (0173)

One transaction updates every page that has text: 1.4 s at 40,000 pages, 18 s at 400,000 (dead rows equal to the table, which grew to 244 MB). Anything updating those pages waits: processing and page actions. Production hardware will differ.

**Change:** check the page count first (`select count(*) from app.pages;`). Below about 100,000, merge at a quiet time and change nothing. Above that, take the `update` out of 0173 and run it as a script in batches of a few thousand pages, committing each batch (a migration file is one transaction, so it cannot batch itself).

### 3. A busy database can stop the deploy half-way, or abort a request (0169, 0170, 0244, and others with AX)

- With a transaction that had read `facts` held open for 12 s, the push failed at 0170 after `lock_timeout` (3 s). 0094–0169 stayed applied. **Every read and write of `facts` queued behind the waiting `alter table` for those 3 s.**
- A transaction that reads `cases` and then `pages` while 0169 runs deadlocks with it. In the test Postgres aborted the migration; with other timing the request can be the one aborted.

**Change:** none to the files. Stop or drain the workers and merge when nobody is processing a bundle. If the run fails with `55P03` or `40P01`, run the workflow again (`workflow_dispatch`); it carries on from the file that failed. Check that the new application version cannot start before this workflow succeeds; I did not check Railway's deploy order. The new code needs these columns and, for `on conflict`, the 0172 index.

### 4. 0094 has no `lock_timeout`

If anything holds `ai_request_slots`, the `alter table` waits without limit and every later AI slot request queues behind it until the job times out.

**Change:** in `0094_foundation_lane_slots.sql`, add `set lock_timeout = '3s';` after `set role app_migrator;` and `reset lock_timeout;` before `reset role;`.

### 5. `main`'s code on the new schema: one behaviour difference, ten list checks

- `test_scanning_the_letter_does_not_queue_a_second_read_of_waiting_records`: `main`'s `add_pages` inserts the same pages again after `split_at` is reset, and the 0172 index now refuses (`UniqueViolation`; the read job fails three times). It passes with the index dropped. Same cause as problem 1, and the same conclusion: not reachable through the application as far as I found. **Change:** none for the deploy; `a-streaming` already inserts with `on conflict … do nothing`.
- Ten failures compare the database's tables or purge order with `main`'s `case_tables.py`, which lacks the new tables. Purging runs in the database (`app.purge_case`), so the old worker uses the new order. One of the ten (`test_purge_case_removes_every_row…`) stops at a count comparison before its "no rows left" check, so that check was not exercised for old code. **Change:** none.

### 6. Page states go stale after the backfill (code reading, not run)

`main`'s worker does not write `pages.state`, and the build branch has no caller of `advance_page` yet. Every page processed after 0173 by code that does not write states stays `cut`.

**Change:** add a new pipeline migration (for example 0175) that repeats the 0173 `update`, and ship it with the code that maintains states, before `PIPELINE_PROGRESSIVE_READY` is turned on.

### 7. Rolling back is not just running the down files

The down files restore the schema exactly, but they delete what the new features stored (new tables, new columns, lane slot rows), and they leave `supabase_migrations.schema_migrations` as it was, so a later `db push` would skip all 15.

**Change:** after any down run, `supabase migration repair --status reverted <versions>`. Re-applying after a down was not rehearsed.

## Duplicates query (run before the deploy)

Read-only. It took 0.38 s at 400,000 pages. It returns ids and page numbers only.

```sql
select p.document_id, p.source_page_index, count(*) as copies,
       array_agg(p.bundle_page_no order by p.bundle_page_no) as bundle_page_nos,
       array_agg(p.id order by p.bundle_page_no) as page_ids
  from app.pages p
 where p.source_page_index is not null
 group by p.document_id, p.source_page_index
having count(*) > 1
 order by p.document_id, p.source_page_index;
```

## How it was measured, and choices made

- Locks: each file was run in a transaction, `pg_locks` read before `rollback`, then pushed for real with `supabase db push --include-all --skip-vault` while 12 probes read and wrote `pages`, `facts`, `jobs`, `cases`, `ai_request_slots` and `report_versions`.
- The probes ran as `postgres` without prepared statements, as the application does (`prepare_threshold=None`). A client that did prepare `select *` got `cached plan must not change result type` after a column was added.
- `supabase start` left out studio, edge runtime, logs, image proxy, realtime and postgres-meta.
- The tests ran from a throwaway worktree of `origin/main`. Its parallel runner refuses port 55322, so the port was forwarded to 57322 and that worktree's `config.toml` edited; nothing there was committed.
- Not covered: production's real size and hardware, Supabase's hosted `statement_timeout`, and a live worker processing during the push.
