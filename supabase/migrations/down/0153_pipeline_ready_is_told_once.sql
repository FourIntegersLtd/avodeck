-- 0153 down

set role app_migrator;

drop policy case_processing_job_add on app.case_processing;
drop policy case_processing_job_change on app.case_processing;
revoke insert (case_id, ready_told_at), update (ready_told_at, updated_at) on app.case_processing from app_worker;
alter table app.case_processing drop column ready_told_at;

reset role;
