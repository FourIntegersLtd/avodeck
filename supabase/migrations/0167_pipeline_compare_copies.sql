-- 0167 pipeline: pages that were marked "compared as copies" without a picture hash (the decode crashed, PR 395) are
-- compared after all. The worker's housekeeping calls the function below: it unmarks those pages and queues one
-- `compare_copies` job for each bundle that has them, in one transaction. The job reads stored pictures and words
-- only: no model or reading service. Safe to call again: pages are no longer marked compared without a hash, so a
-- second call finds nothing.

set role app_migrator;

insert into app.job_kind_actions (kind, action, interactive) values ('compare_copies', 'case.upload', false);

create index page_analysis_compared_without_hash on app.page_analysis (bundle_id)
  where phash is null and duplicate_checked_at is not null;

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
      update app.page_analysis a set duplicate_checked_at = null, updated_at = now()
        from app.pages p
       where p.id = a.page_id and a.phash is null and a.duplicate_checked_at is not null
         and a.word_count is not null and p.image_path is not null and not p.quarantined
         and exists (select 1 from app.cases c where c.bundle_id = a.bundle_id and c.status <> 'deleted')
      returning a.bundle_id
    )
    -- One job for each bundle, on its oldest case not on hold, else its oldest (a job of a held case waits).
    -- ADR 0034: cases can share a bundle.
    select distinct on (c.bundle_id) c.id as case_id from app.cases c
     where c.bundle_id in (select bundle_id from unmarked) and c.status <> 'deleted'
     order by c.bundle_id, c.on_hold, c.created_at, c.id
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
