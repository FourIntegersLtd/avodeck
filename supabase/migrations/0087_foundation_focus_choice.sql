-- 0087 foundation: the user's choice of focused review, beneath the staff flag `focus_filter` (decision 0039, amended).
-- Focused review is on for a case only when the flag is on for the case's named expert AND the choice resolves to on:
-- the case's own choice if one was made, else the named expert's account default, else off.
-- * `people.focus_review_default`: the person's own default for their cases. They change it themselves (the people
--   policy `people_self` already lets a person change their own row); it starts off.
-- * `focus_case_choices`: the case's own choice, one row per case, with who set it and when. The named expert writes
--   (`question.confirm`, as the issues and words, and the row must name them); anyone who can see the case's content
--   reads (`case.view_content`); a job reads its own case's row. Nothing deletes a row, so switching a case off keeps
--   every focus row and switching it on again picks up the same version (decision 0039, Rollback). Rule 9.
-- * `app.case_expert_focus_default(case)`: the named expert's account default for one case, to the case's own job and
--   to an API caller who may see the case's content, so a case member and the worker read the same answer as the
--   expert although `people` shows each person only their own row. The staff flag for the expert is the existing
--   `app.case_expert_flag` (0612, 0613).
-- * Deleted with the case: it joins the purge order just before `case_subject_identity`, in the same place as
--   `PURGE_ORDER` in api/app/core/contracts/case_tables.py (9016 sets it again last).

set role app_migrator;

alter table app.people add column focus_review_default boolean not null default false;

create table app.focus_case_choices (
  case_id uuid primary key references app.cases (id) on delete cascade,
  enabled boolean not null,
  set_by uuid not null,  -- no foreign key: the choice outlives the person's account, as a confirmed version does
  created_at timestamptz not null default now(),
  set_at timestamptz not null default now()
);

create function app.focus_case_choices_touch() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  new.set_at := now();
  return new;
end
$$;
create trigger focus_case_choices_touch before update on app.focus_case_choices
  for each row execute function app.focus_case_choices_touch();

alter table app.focus_case_choices enable row level security;
revoke delete, truncate on app.focus_case_choices from app_api, app_worker;
revoke insert, update on app.focus_case_choices from app_worker;

create policy focus_case_choices_view on app.focus_case_choices for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy focus_case_choices_add on app.focus_case_choices for insert to app_api
  with check (app.can_access_case(case_id, 'question.confirm') and set_by = app.current_person_id());
create policy focus_case_choices_change on app.focus_case_choices for update to app_api
  using (app.can_access_case(case_id, 'question.confirm'))
  with check (app.can_access_case(case_id, 'question.confirm') and set_by = app.current_person_id());
create policy focus_case_choices_job on app.focus_case_choices for select to app_worker
  using (case_id = app.current_job_case_id());

select app.use_accessible_id_sets();

create function app.case_expert_focus_default(p_case_id uuid) returns boolean
  language sql stable
  security definer
  set search_path = ''
as $$
  select coalesce((
    select p.focus_review_default
    from app.cases c join app.people p on p.id = c.named_expert_id
    where c.id = p_case_id
      and (coalesce(session_user = 'app_worker' and app.current_job_case_id() = p_case_id, false)
           or app.can_access_case(p_case_id, 'case.view_content'))
  ), false)
$$;

revoke all on function app.case_expert_focus_default(uuid) from public;
grant execute on function app.case_expert_focus_default(uuid) to app_api, app_worker;

do $do$
declare
  current_order text[] := app.case_purge_order();
  at integer;
  spliced text[];
begin
  select coalesce(array_agg(t order by n), '{}') into current_order
    from unnest(current_order) with ordinality as u (t, n) where t <> 'focus_case_choices';
  at := coalesce(array_position(current_order, 'case_subject_identity'), array_position(current_order, 'case_subject_keys'));
  if at is null then
    raise exception 'case_subject_keys is not in the purge order';
  end if;
  spliced := current_order[1:at - 1] || array['focus_case_choices'] || current_order[at:];
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    spliced
  );
end
$do$;

reset role;
