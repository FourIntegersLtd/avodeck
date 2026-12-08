-- 0613 report: only the worker role may act as a case's job in `app.case_expert_flag` (review of 0612).
--
-- `app.job_case_id` is a plain session setting, so an `app_api` session could set it to another case's id and learn
-- that case's named-expert flag through the job branch. The branch now also requires the connecting role to be
-- `app_worker`, as foundation migration 0027 does for the report-input check. The function is security definer, so
-- `current_user` is its owner; `session_user` is the role that connected, which is the one to test. The API role
-- still gets the answer for a case it can see (`can_access_case`). Same search path, schema-qualified names, grants.

set role app_migrator;

create or replace function app.case_expert_flag(p_case_id uuid, p_key text) returns boolean
  language sql stable
  security definer
  set search_path = ''
as $$
  with expert as (
    select c.named_expert_id as id from app.cases c
    where c.id = p_case_id
      and (coalesce(session_user = 'app_worker' and app.current_job_case_id() = p_case_id, false)
           or app.can_access_case(p_case_id, 'case.view_metadata'))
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

reset role;
