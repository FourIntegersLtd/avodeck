-- 0187 pipeline: a `reconcile_review` left for the hold does not stand in for one that runs (follows 0186). A worker
-- from before 0186 that is still running during a deploy does not know the kind runs on a held case: it leaves the job
-- `queued` with `case_on_hold`, and nothing hands it back until the hold ends.

set role app_migrator;
set lock_timeout = '3s';

create or replace function app.pipeline_queue_review_reconcile(p_queue text, p_code_version text) returns integer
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
    select l.case_id, c.on_hold from app.case_review_ledgers l
      join app.cases c on c.id = l.case_id and c.status <> 'deleted'
     where (l.initialised_at is null and not exists (
             select 1 from app.jobs j
              where j.case_id = l.case_id
                and (j.kind = 'reconcile_review' and not (c.on_hold and (j.status = 'paused' or j.error_code is not distinct from 'case_on_hold'))
                     or j.kind = 'compare_copies' and not c.on_hold)
                and j.created_at >= l.updated_at))
        or exists (
             select 1 from app.jobs s
              where s.case_id = l.case_id and s.id is distinct from l.reconciled_job_id
                and (s.status = 'failed' and s.kind in ('process_bundle', 'process_pages', 'reprocess_case',
                       'retry_unread_pages', 'extract_entries', 'score_focus')
                  or s.status = 'done' and s.kind = 'score_focus')
                and s.finished_at > l.updated_at and not exists (
                  select 1 from app.jobs j
                   where j.case_id = l.case_id
                     and (j.kind = 'reconcile_review' and not (c.on_hold and (j.status = 'paused' or j.error_code is not distinct from 'case_on_hold'))
                     or j.kind = 'compare_copies' and not c.on_hold)
                     and j.created_at >= s.finished_at))
     for update of l skip locked
  loop
    insert into app.jobs (case_id, kind, priority, code_version)
      values (r.case_id, case when r.on_hold then 'reconcile_review' else 'compare_copies' end, 0, p_code_version)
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

reset lock_timeout;
reset role;
