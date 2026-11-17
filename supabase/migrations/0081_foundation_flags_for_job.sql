-- 0081 foundation: a job reads the feature flags set for its case's named expert.
-- A route evaluates a flag for the signed-in person: their own flags and those of their organisations. The worker has
-- no person, and its policy showed only global and cell flags, so a flag turned on for one person or organisation
-- (such as `focus_filter`) showed a screen but never ran the job behind it. A job now reads the flags of the case's
-- named expert, the person the routes would evaluate them for: their own and their organisations' (memberships not
-- ended), never anyone else's. Safe to run again.

set role app_migrator;

create or replace function app.job_expert_id() returns uuid
  language sql stable
  security definer
  set search_path = ''
as $$
  select c.named_expert_id from app.cases c where c.id = app.current_job_case_id()
$$;

create or replace function app.job_expert_org_ids() returns uuid[]
  language sql stable
  security definer
  set search_path = ''
as $$
  select coalesce(array_agg(m.organisation_id), '{}')
  from app.memberships m
  where m.person_id = app.job_expert_id() and m.ended_at is null
$$;

revoke all on function app.job_expert_id(), app.job_expert_org_ids() from public;
grant execute on function app.job_expert_id(), app.job_expert_org_ids() to app_worker;

drop policy if exists feature_flags_job on app.feature_flags;
create policy feature_flags_job on app.feature_flags for select to app_worker
  using (app.current_job_case_id() is not null and (
    scope in ('global', 'cell')
    or (scope = 'person' and scope_id = app.job_expert_id())
    or (scope = 'organisation' and scope_id = any (app.job_expert_org_ids()))));

reset role;
