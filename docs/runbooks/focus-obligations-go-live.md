# Going live with focused review's page obligations

For the person merging `build/focus-obligations` into `main`. Every SQL statement here is run by `scripts/rehearse_focus_upgrade.sh` on a throwaway local database with made-up cases; it reads them from this file. The `gh`, `railway` and Supabase SQL editor steps touch the live cell, so they were **not** rehearsed: only their syntax was checked against `gh` 2.89 and Railway CLI 5.91.

Run the SQL in the cell's database as its owner (the Supabase SQL editor). Each statement returns counts only. Never paste the output of `railway variable list` without the `grep` shown: it prints every secret.

## Do not start until

1. #521 (`sync/main-into-focus`) is merged into `build/focus-obligations`. It holds every package but P6a and P8, and `main` with pipeline v4.
2. CI is green on that merge, and the rehearsal has passed on it:
   ```
   NEW_REF=origin/build/focus-obligations scripts/rehearse_focus_upgrade.sh
   ```
   Expect `nothing lost, nothing changed` and a last line starting `== done`. Needs Docker, the Supabase CLI, `psql` and Poetry. `SKIP_TESTS=1` leaves out the four test-suite runs.
3. P1e is in #521. It gives back the button to read a page again, and reconciles cases on hold (`reconcile_review`).

## Why this order

| | What happens | Seen in the rehearsal |
|---|---|---|
| New code, old tables | **No page opens.** | Picture 500, marking read 422, facts 500, on every case; 708 tests fail |
| Old code, new tables | Reading page by page and signing work. Until the new API is live, in focused review **an entry cannot be marked read** (the old code cannot write the new receipt), and **adding search words, rewording an issue or setting issues up fails** (0386 replaces the unique index the old statement names). | Pages 200; 83 of 1,603 tests fail |
| New code, new tables, case not reconciled | Pages open and can be marked read, but **the suggestions on every page already read are shut** | Facts 423 on every case, flag off |
| A case an **old** worker finished after the migrations | **Its pages do not open at all**, and nothing queues it | Picture 503 until the repair in step 4 |
| An old worker takes the reconciliation jobs | They end `done` with nothing reconciled, and are not queued again | 14 of 14 such cases stayed waiting until the repair |
| Old API, new workers, reconciled | Everything opens | Pages and facts 200 |
| A browser tab opened before the new API | Marking a page read fails until the tab is reloaded | 422 |

So: migrations, then workers, then reconcile, then the API and web app. Do it at a quiet time with no bundle being processed, and go from step 2 to step 5 without a break: focused review is partly broken in between.

## 1. Before

<!-- sql: before -->
```sql
select (select count(*) from app.cases where status <> 'deleted') as cases,
       (select count(*) from app.pages) as pages,
       (select count(*) from app.page_reads) as reads,
       (select count(*) from app.report_versions where status = 'served') as served_versions,
       (select count(*) from app.jobs where status = 'running') as jobs_running;
```

Expect `jobs_running` 0; if not, wait. Keep the other four numbers for step 5. Note the commit that is live, for stepping back: `git rev-parse origin/main`.

**Way back:** nothing has changed.

## 2. Migrations, from the build branch

```
gh workflow run deploy-migrations.yml --ref build/focus-obligations
gh run list --workflow deploy-migrations.yml --limit 1
```

Expect `completed success` within a minute or so (the run for v4's 15 migrations took 34 s), and the dry-run step to list only the files the rehearsal names under "migrations to apply".

Time each migration ran, so the longest it held its locks, on a local database with 44,054 pages (40,000 in one case), four runs:

| Migration | Ran for | What waits meanwhile |
|---|---|---|
| 0180 | 1.8 to 3.0 s | Writes to `cases` and `pages` |
| 0250 | 1.1 to 1.7 s | Everything that touches `page_reads`, `pages` or `people`: reading, and most requests |
| 0182 | 0.02 to 0.04 s | The AI read of entries (`focus_ai_reads`); writes to `cases` |
| 0185 | 0.01 s | The AI read of entries (one run) |
| 0186 | not timed: one row and one function | Nothing |
| 0187 | not timed: one function, added after the go-live | Nothing |
| 0386 | 0.01 s | Search words (`focus_terms`) |
| 0181, 0183, 0184 | 0.02 to 0.03 s each | Writes to `cases`, `pages`, `people`, `jobs`, `focus_versions` |
| 9030, 9032, 9033 | under 0.01 s each | Nothing |

The live database is a different size and machine, so expect the same order, not the same numbers.

0180, 0181, 0182, 0184, 0185, 0186 and 0250 give up after waiting 3 s for a lock; run the workflow again, and it carries on from the one that stopped. **0183 and 0386 have no such limit**: if the run has not ended after 3 minutes, cancel it (`gh run cancel <id>`), wait for running jobs to end and run it again.

**Way back:** leave the tables. The old code works with them, except for the two focused-review faults in the table above, so do not stay here long. **0250 cannot be undone once one page has been read with the new code**: its down file refuses, because the read log is append-only.

## 3. Workers, at the build branch's commit

List the services first; the demo layout has only `worker`. Do the same for `worker-interactive` if it is there.

```
railway status
railway redeploy --help
```

`railway redeploy` has no option to choose a commit in the version used on 1 January 2027, so the workers could not go first. If yours still has none, go to step 5 and do step 4 straight after it: suggestions on pages already read are shut until step 4 is finished.

**Way back:** the one in step 5. Nothing has been deployed yet.

## 4. Reconcile every case

The new worker queues the jobs when it starts. Count what is left:

<!-- sql: waiting -->
```sql
with states as (
  select c.id, c.on_hold, l.case_id is null as no_row,
         exists (select 1 from app.jobs j where j.case_id = c.id and j.status in ('queued', 'running', 'paused')
                  and j.kind in ('process_bundle', 'process_pages', 'reprocess_case', 'retry_unread_pages',
                                 'extract_entries', 'score_focus', 'compare_copies',
                                 'reconcile_review')) as work_left,
         l.reconciled_at is not null and l.pages_reconciled = l.pages_total
           and not exists (select 1 from app.jobs j where j.case_id = c.id and j.id is distinct from l.reconciled_job_id
                            and j.finished_at > l.reconciled_at
                            and j.kind in ('process_bundle', 'process_pages', 'reprocess_case', 'retry_unread_pages',
                                           'extract_entries', 'score_focus')) as reconciled
    from app.cases c left join app.case_review_ledgers l on l.case_id = c.id
   where c.status <> 'deleted' and exists (select 1 from app.pages p where p.bundle_id = c.bundle_id)
)
select count(*) as cases_with_pages,
       count(*) filter (where reconciled) as reconciled,
       count(*) filter (where reconciled is not true and on_hold) as waiting_on_hold,
       count(*) filter (where reconciled is not true and not on_hold and work_left) as waiting_for_a_job,
       count(*) filter (where reconciled is not true and not on_hold and not work_left) as waiting_other,
       count(*) filter (where no_row) as no_ledger_row
  from states;
```

Expect `waiting_for_a_job` to fall to 0. In the rehearsal a 4,000-page case took 27 to 41 s; small cases were not timed; small cases took under a second each.

When it is 0, run the repair once. It queues the cases an old worker took or finished in between; the worker picks them up in its next housekeeping round. It changes nothing for a case that is complete or has a job waiting.

<!-- sql: repair -->
```sql
insert into app.case_review_ledgers (case_id, pages_total, pages_versioned, pages_reconciled)
select c.id, count(*), 0, 0
  from app.cases c
  join app.pages p on p.bundle_id = c.bundle_id and not p.quarantined
   and not exists (select 1 from app.documents d where d.split_of_page_id = p.id)
  left join app.case_review_ledgers l on l.case_id = c.id
 where c.status <> 'deleted'
   and not exists (select 1 from app.jobs j where j.case_id = c.id and j.status in ('queued', 'running', 'paused')
                    and j.kind in ('process_bundle', 'process_pages', 'reprocess_case', 'retry_unread_pages',
                                   'extract_entries', 'score_focus', 'compare_copies',
                                   'reconcile_review'))
 group by c.id, l.case_id, l.initialised_at
having l.initialised_at is null
    or bool_or(not exists (select 1 from app.page_source_versions v
                            where v.page_id = p.id and v.superseded_at is null))
    or bool_or(p.text_source is not null and not exists (select 1 from app.page_text_versions t
                                                          where t.page_id = p.id and t.superseded_at is null))
on conflict (case_id) do update
   set initialised_at = null, reconciled_at = null, reconciled_job_id = null, updated_at = now();
```

Then count again, and repeat until the repair says `INSERT 0 0`. What may be left:

- `waiting_on_hold`: falls to 0 like the others; a case on hold is reconciled by its own job, `reconcile_review`.
- `waiting_other`: processing never finished (press "Try again" on the case), or focused review is on and the expert has not set the period to read in full. It also counts a case read before entries existed, which is never reconciled and needs nothing: with focused review off, signing asks for every page read and no ledger.
- `no_ledger_row` must be 0. A case with no pages has no row and is not counted; it gets one when its bundle is processed.

**Way back:** none needed. The rows are not read by the old code.

## 5. Merge, and check

Merge the pull request from `build/focus-obligations` to `main`. The API, workers and web app deploy from it; the migrations workflow runs again and finds nothing to apply.

```
railway deployment list --service api --limit 2
curl -fsS -o /dev/null -w '%{http_code}\n' https://api.avodeck.com/v1/cell
```

Expect `SUCCESS` for the merge commit, and `200`. Then:

1. Run the repair in step 4 again, until `INSERT 0 0`.
2. Run the statement in step 1 again: `served_versions` is the same, and `reads` is the same or higher.
3. In a synthetic case, reload the browser, open a page read before, and see its suggestions. Open an unread page and press "I've read this page".

**Way back:** put the old code back but keep the migration files, or the migrations workflow fails on versions it does not know:

```
git switch -c revert/focus-obligations origin/main
git revert -m 1 --no-commit <merge commit>
git checkout <merge commit> -- supabase/migrations
git commit -m "revert: focused review's page obligations, tables kept"
```

Open and merge that pull request. Reads made with the new code stay and still count; the two focused-review faults of old code on the new tables come back with it.

## 6. Switch `FOCUS_OBLIGATIONS` on

**Before P6a only.** Once P6a is merged nothing reads this variable: setting or deleting it changes nothing, and it is no way back.

**Only with P1e live.** Without it, a page read before the upgrade that now has to be read again says it is already read, so the reading screen shows no "I've read this page" button and the expert cannot finish. In the rehearsal a case read in full had 2 such pages out of 2. This counts the cases and pages that have such a page to read again:

<!-- sql: reread -->
```sql
select count(distinct o.case_id) as cases, count(distinct o.page_id) as pages
  from app.page_review_obligations o
  join app.cases c on c.id = o.case_id and c.status not in ('deleted', 'settled', 'withdrawn')
  join app.page_source_versions v on v.id = o.source_version_id and v.superseded_at is null
 where not exists (select 1 from app.page_review_dispositions d where d.obligation_id = o.id)
   and exists (select 1 from app.page_reads r where r.case_id = o.case_id and r.page_id = o.page_id
                and r.person_id = c.named_expert_id and r.source_version_id is null)
   and not exists (select 1 from app.page_reads r where r.case_id = o.case_id and r.page_id = o.page_id
                    and r.person_id = c.named_expert_id and r.counts_for_citing
                    and r.source_version_id = o.source_version_id);
```

Without P1e, go on only if both numbers are 0. With it they are only how much reading the experts will be asked for.

The API (signing) and the workers (the final check and the report) both read it. Set it on `api`, `worker` and, if there, `worker-interactive`. Each restarts. The value is `1`. Any other word but `yes` or `true`, `on` included, makes every final check fail with an error.

```
railway variable set FOCUS_OBLIGATIONS=1 --service api > /dev/null
railway variable set FOCUS_OBLIGATIONS=1 --service worker > /dev/null
railway variable list --service api --kv | grep '^FOCUS_OBLIGATIONS='
railway variable list --service worker --kv | grep '^FOCUS_OBLIGATIONS='
```

Expect `FOCUS_OBLIGATIONS=1` twice, and both services `SUCCESS`. Then run "Check my report" on a synthetic case. With focused review on it lists "You have read every page you need to read"; while a case is not reconciled it says "Still checking the pages" and today's check decides. No rehearsed case became able to sign because of the flag.

**Way back:** `railway variable delete FOCUS_OBLIGATIONS --service api` and the same for each worker. Nothing is lost.

## 7. Removing the old path (P6a)

Merge it only when all of these hold:

- The flag has been on, and a report has been checked and signed with it on.
- Step 4's count shows `waiting_on_hold`, `waiting_for_a_job` and `waiting_other` all 0. After P6a a case with focused review on that is not reconciled cannot be signed.
- P1e is live.
- P6a still asks for **every page** when focused review is off. Such a case owes only pages that failed to process: in the rehearsal one with three unread pages owed none, so without `all_pages_read` it could be signed unread.

**Way back:** only by reverting P6a's merge. There is no flag after it.

## The live run, 1 January 2027

- 17:29 to 17:39 UTC, by the fallback in step 3. The migrations took about 4 s. #525 was merged to `main` as `20b45ac82`; `api`, `worker`, `worker-interactive` and `cron` all came up.
- Before and after: 8 cases, 1,009 pages, 121 reads, no served version, no running job. The repair had nothing to do.
- 2 of the 4 cases with pages are reconciled. The other 2 wait on a `process_bundle` job paused before this release, one by the cost guard and one cancelled. They were left alone, because going on with them costs money. Today's check decides for them.
- `FOCUS_OBLIGATIONS=1` is set on all four services. 1 case has 44 pages to read again.
- P6a was merged at 23:13 UTC as `9131d1e6c` (PR #526), on the founder's word and before the first condition of step 7 was met (ADR 0051). Migrations `0188` and `0189` are applied, and `FOCUS_OBLIGATIONS` is deleted from the four services. The counts of reconciled and waiting cases did not change.
- **Still owed:** "Check my report" and signing on a live case. It needs a signed-in expert.

## What cannot be undone

- 0250, after the first page read with the new code.
- Reads, obligations and their transfers: append-only.
- The old check, once P6a is merged, except by reverting it.

## What the rehearsal showed

The last complete run, with the tests, was on 1 January 2027: `main` with pipeline v4 against #521 at `6153817a`. Two earlier complete runs on the packages merged by hand gave the same results. P1e was not in any of them: rehearse again once it is merged, and expect `0 hidden` on every `FINISH` line.

- 17 cases before the upgrade and one finished in the gap: not started, processing, ready with focus on and off, part read, read in full, drafted, served, on hold, closed, deleted, pages cut in two and copied, 4,000 pages, and 40,000 bare pages.
- All 2,024 reads and both served versions were the same before and after, and every case's log chain was sound.
- 13 of 16 cases with pages were reconciled, 2,680 obligations. The rest: one on hold, one whose processing had failed, and the 40,000 bare pages, which have no words. A second round changed nothing.
- Final checks gave the same answer in every gap and with the flag off. With it on, no case became able to sign; the two that could still can.

**Tests in each gap.** Only the tests that name what the migrations change were run, each failure then checked against the matching tables:

| | Failed only because of the gap | Mostly |
|---|---|---|
| New code, old tables (HTTP tests) | 708 | Opening, reading and checking pages, the timeline, search words, the final check |
| Old code, new tables (HTTP and database tests) | 83 | Search words and issues; reading an entry; which pages were opened. Some write the old receipt table themselves, so they fail whatever the code does |
