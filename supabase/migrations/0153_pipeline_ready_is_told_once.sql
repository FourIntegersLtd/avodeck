-- 0153 pipeline: "Your bundle is ready" is said once for the same pages (N-030). Two jobs queued before
-- the files were split both saw new pages and both told the expert. The job now claims the telling on the
-- case's row, and only when pages were split since the last time.

set role app_migrator;

alter table app.case_processing add column ready_told_at timestamptz;

grant insert (case_id, ready_told_at), update (ready_told_at, updated_at) on app.case_processing to app_worker;
create policy case_processing_job_add on app.case_processing for insert to app_worker
  with check (case_id = app.current_job_case_id());
create policy case_processing_job_change on app.case_processing for update to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

reset role;
