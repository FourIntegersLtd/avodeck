-- 0612 report: the "What I reviewed" appendix reads the flag for the case's named expert and how each page was read
-- (decision 0039, flag `focus_filter`).
--
-- * `app.case_expert_flag(case, key)`: whether a feature flag is on for the case's NAMED EXPERT, worked out as a route
--   works it out for a person (their own flag, else any of their organisations', else the cell's, else global; 0081
--   gives a job the same view). The appendix and the final check are about the expert's report, so a viewer, an
--   assistant or an organisation admin who opens the report must see the same answer as the expert and as the worker
--   that builds it. Only for a case the caller can see (or the job's own case); anyone else gets false.
-- * The worker reads `page_pictures_served` (reader, 0233) for the job's own case: the appendix says which pages the
--   expert opened and did not read, and which they never opened. Select only; ids and times, never page text.

set role app_migrator;

create or replace function app.case_expert_flag(p_case_id uuid, p_key text) returns boolean
  language sql stable
  security definer
  set search_path = ''
as $$
  with expert as (
    select c.named_expert_id as id from app.cases c
    where c.id = p_case_id
      and (app.current_job_case_id() = p_case_id or app.can_access_case(p_case_id, 'case.view_metadata'))
  ),
  applied as (
    select f.enabled,
      case f.scope when 'person' then 3 when 'organisation' then 2 when 'cell' then 1 else 0 end as level
    from app.feature_flags f cross join expert e
    where f.key = p_key and (
      f.scope in ('global', 'cell')
      or (f.scope = 'person' and f.scope_id = e.id)
      or (f.scope = 'organisation' and f.scope_id in (
        select m.organisation_id from app.memberships m where m.person_id = e.id and m.ended_at is null)))
  )
  select coalesce(bool_or(a.enabled), false) from applied a where a.level = (select max(level) from applied)
$$;

revoke all on function app.case_expert_flag(uuid, text) from public;
grant execute on function app.case_expert_flag(uuid, text) to app_api, app_worker;

grant select on app.page_pictures_served to app_worker;

create policy page_pictures_served_job on app.page_pictures_served for select to app_worker
  using (exists (
    select 1 from app.pages p join app.cases c on c.bundle_id = p.bundle_id
    where p.id = page_id and c.id = app.current_job_case_id()));

reset role;
