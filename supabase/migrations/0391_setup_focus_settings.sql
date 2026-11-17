-- 0391 setup (slice C): the one optional date of a case's focus (decision 0039, Safeguards: always-shown records).
-- * `focus_settings.index_date`: the date of the event the case is about, as the expert gave it while it waits for
--   the next confirm. `POST /focus/confirm` copies it into the version's snapshot (`index_date`); a confirmed
--   version never changes. One row per case, made when a date is first given; clearing it sets the column to null.
-- * The named expert writes (`question.confirm`, as the issues and words); anyone who can see the case's content
--   reads (`case.view_content`). The app cannot delete the row. Rule 9.
-- * Deleted with the case: it joins the purge order (app.case_purge_order(), migration 0017) just before
--   `case_subject_identity` (0397, when it is there) and `case_subject_keys`, in the same place as `PURGE_ORDER` in api/app/core/contracts/case_tables.py. The list is
--   read from the current function and the table spliced in, so the entries other slices added stay.

set role app_migrator;

create table app.focus_settings (
  case_id uuid primary key references app.cases (id) on delete cascade,
  index_date date,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create function app.focus_settings_touch() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end
$$;
create trigger focus_settings_touch before update on app.focus_settings
  for each row execute function app.focus_settings_touch();

alter table app.focus_settings enable row level security;
revoke delete, truncate on app.focus_settings from app_api, app_worker;
revoke insert, update on app.focus_settings from app_worker;

create policy focus_settings_view on app.focus_settings for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy focus_settings_add on app.focus_settings for insert to app_api
  with check (app.can_access_case(case_id, 'question.confirm'));
create policy focus_settings_change on app.focus_settings for update to app_api
  using (app.can_access_case(case_id, 'question.confirm'))
  with check (app.can_access_case(case_id, 'question.confirm'));
create policy focus_settings_job on app.focus_settings for select to app_worker
  using (case_id = app.current_job_case_id());

select app.use_accessible_id_sets();

do $do$
declare
  current_order text[] := app.case_purge_order();
  at integer;
  spliced text[];
begin
  select coalesce(array_agg(t order by n), '{}') into current_order
    from unnest(current_order) with ordinality as u (t, n) where t <> 'focus_settings';
  at := coalesce(array_position(current_order, 'case_subject_identity'), array_position(current_order, 'case_subject_keys'));
  if at is null then
    raise exception 'case_subject_keys is not in the purge order';
  end if;
  spliced := current_order[1:at - 1] || array['focus_settings'] || current_order[at:];
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    spliced
  );
end
$do$;

reset role;
