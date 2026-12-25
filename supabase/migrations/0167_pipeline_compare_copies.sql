-- 0167 pipeline: pages that were marked "compared as copies" without a picture hash (the decode crashed, PR 395) are
-- compared after all. The worker's housekeeping calls the function below: it unmarks those pages and queues one
-- `compare_copies` job for each bundle that has them, in one transaction. The job reads stored pictures and words
-- only: no model or reading service. Safe to call again: pages are no longer marked compared without a hash, so a
-- second call finds nothing. A comparison that failed is queued again, a bounded number of times.

set role app_migrator;

insert into app.job_kind_actions (kind, action, interactive) values ('compare_copies', 'case.upload', false);

create index page_analysis_compared_without_hash on app.page_analysis (bundle_id)
  where phash is null and duplicate_checked_at is not null;
create index jobs_compare_copies on app.jobs (case_id, created_at) where kind = 'compare_copies';

create function app.pipeline_queue_copy_compare(p_queue text, p_code_version text) returns integer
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
    with unmarked as (
      -- Only the case that read a page can open its picture and words (they are sealed with its key), so the job is
      -- queued on the case named in the picture's path, even when others share the bundle (ADR 0034). A job of a
      -- case on hold waits until it resumes.
      update app.page_analysis a set duplicate_checked_at = null, updated_at = now()
        from app.pages p, app.cases s
       where p.id = a.page_id and a.phash is null and a.duplicate_checked_at is not null
         and a.word_count is not null and not p.quarantined
         and s.id::text = split_part(p.image_path, '/', 2) and s.status <> 'deleted'
      returning s.id as case_id
    ), unfinished as (
      -- A comparison that failed (an older worker does not know the kind) is queued again, its pages being unmarked
      -- already: not at once, and at most five in all for a case.
      select l.case_id from (
        select distinct on (j.case_id) j.case_id, j.status, j.finished_at from app.jobs j
         where j.kind = 'compare_copies' order by j.case_id, j.created_at desc, j.id desc
      ) l
        join app.cases c on c.id = l.case_id and c.status <> 'deleted'
       where l.status = 'failed' and l.finished_at < now() - interval '15 minutes'
         and (select count(*) from app.jobs n where n.case_id = l.case_id and n.kind = 'compare_copies') < 5
    )
    select case_id from unmarked union select case_id from unfinished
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
revoke execute on function app.pipeline_queue_copy_compare(text, text) from public, app_api, app_worker;
grant execute on function app.pipeline_queue_copy_compare(text, text) to app_worker;

reset role;
