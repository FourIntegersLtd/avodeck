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

reset role;
