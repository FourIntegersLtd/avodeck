-- 0182 pipeline: how far a case's obligations are built (ninth review 4.3), and stale AI answers (section 5).
--
-- * `case_review_ledgers`: written only by the worker's reconciliation. A missing row, or no `reconciled_at`, means
--   "not reconciled", never "nothing to read". `reconciled_job_id` is the job that reconciled: it reconciles as its
--   last step, so it always ends after `reconciled_at`, and that end alone does not count as a run since. Every other
--   job does. A job takes its own id off when it starts again, so an attempt that changes pages and does not get to
--   reconcile counts like any other run.
-- * `focus_ai_reads` gains `not_eligible` (with why) and `stale`: an answer about words that changed while the model
--   was asked keeps its grade for history but is never a read. A claim is the row itself (0164), so the one
--   `text_version_id` covers both.
-- * `app.pipeline_queue_review_reconcile` is called by the worker's housekeeping (the queue's name is the worker's):
--   it queues the reconciliation once for each case that existed here or whose reconciliation failed in a run, and
--   again after a focus sort (a new period changes what is core) or a failed run that ended since the ledger last
--   changed. The job kind is `compare_copies`, whose handler reconciles.

set role app_migrator;
set lock_timeout = '3s';

create table app.case_review_ledgers (
  case_id uuid primary key references app.cases (id) on delete restrict,
  initialised_at timestamptz,
  reconciled_at timestamptz,
  reconciled_job_id uuid,  -- no foreign key: jobs are purged on their own schedule, and one that is gone counts for nothing
  pages_total integer not null check (pages_total >= 0),
  pages_versioned integer not null check (pages_versioned >= 0),
  pages_reconciled integer not null check (pages_reconciled >= 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table app.case_review_ledgers enable row level security;
revoke all on app.case_review_ledgers from app_api, app_worker;
grant select on app.case_review_ledgers to app_api, app_worker;
grant insert, update on app.case_review_ledgers to app_worker;
create policy case_review_ledgers_view on app.case_review_ledgers for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content')));
create policy case_review_ledgers_job on app.case_review_ledgers to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

alter table app.focus_ai_reads
  add column page_id uuid,
  add column text_version_id uuid,
  add column not_eligible_reason text check (not_eligible_reason in ('no_words', 'too_long')),
  add constraint focus_ai_reads_text_version_has_a_page check (text_version_id is null or page_id is not null),
  add constraint focus_ai_reads_text_version_fk foreign key (text_version_id, page_id, case_id)
    references app.page_text_versions (id, page_id, case_id) on delete restrict,
  add constraint focus_ai_reads_not_eligible_says_why
    check ((status = 'not_eligible') = (not_eligible_reason is not null));

alter table app.focus_ai_reads drop constraint focus_ai_reads_status_check;
alter table app.focus_ai_reads add constraint focus_ai_reads_status_check
  check (status in ('asking', 'read', 'not_read', 'not_eligible', 'stale'));
alter table app.focus_ai_reads drop constraint focus_ai_reads_read_has_a_grade;
alter table app.focus_ai_reads add constraint focus_ai_reads_read_has_a_grade
  check ((status <> 'read' or grade is not null) and (grade is null or status in ('read', 'stale')));

insert into app.case_review_ledgers (case_id, pages_total, pages_versioned, pages_reconciled)
select c.id, count(p.id), 0, 0
  from app.cases c join app.pages p on p.bundle_id = c.bundle_id
 where c.status <> 'deleted'
 group by c.id;

create function app.pipeline_queue_review_reconcile(p_queue text, p_code_version text) returns integer
  language plpgsql
  security definer
  set search_path = procrastinate, pg_catalog
as $$
declare
  r record;
  v_job uuid;
  v_count integer := 0;
begin
  for r in
    select l.case_id from app.case_review_ledgers l
      join app.cases c on c.id = l.case_id and c.status <> 'deleted'
     where (l.initialised_at is null and not exists (
             select 1 from app.jobs j
              where j.case_id = l.case_id and j.kind = 'compare_copies' and j.created_at >= l.updated_at))
        or exists (
             select 1 from app.jobs s
              where s.case_id = l.case_id and s.id is distinct from l.reconciled_job_id
                and (s.status = 'failed' and s.kind in ('process_bundle', 'process_pages', 'reprocess_case',
                       'retry_unread_pages', 'extract_entries', 'score_focus')
                  or s.status = 'done' and s.kind = 'score_focus')
                and s.finished_at > l.updated_at and not exists (
                  select 1 from app.jobs j
                   where j.case_id = l.case_id and j.kind = 'compare_copies' and j.created_at >= s.finished_at))
     for update of l skip locked
  loop
    insert into app.jobs (case_id, kind, priority, code_version)
      values (r.case_id, 'compare_copies', 0, p_code_version)
      returning id into v_job;
    perform procrastinate_defer_jobs_v1(array[row(
      p_queue, 'run_job', 0, 'case:' || r.case_id::text, null,
      jsonb_build_object('job_id', v_job, 'case_id', r.case_id), null
    )::procrastinate_job_to_defer_v1]);
    v_count := v_count + 1;
  end loop;
  return v_count;
end
$$;
revoke execute on function app.pipeline_queue_review_reconcile(text, text) from public, app_api, app_worker;
grant execute on function app.pipeline_queue_review_reconcile(text, text) to app_worker;

reset lock_timeout;
reset role;
