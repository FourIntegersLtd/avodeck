-- Back to before 0081: a job sees only the global and cell feature flags again.
set role app_migrator;
drop policy if exists feature_flags_job on app.feature_flags;
create policy feature_flags_job on app.feature_flags for select to app_worker
  using (app.current_job_case_id() is not null and scope in ('global', 'cell'));
drop function if exists app.job_expert_org_ids();
drop function if exists app.job_expert_id();
reset role;
