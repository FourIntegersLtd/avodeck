-- 0231 reader: the spot check of the "not matched" pile (decision 0039, screen S09c).
--
-- * `focus_spot_checks`: one draw for each (case, focus version): the seed, the entries drawn from the `none` pile
--   and the expert's answer for each (`relevant` or `not_relevant`). Ids, numbers and answers only, never page text
--   (rule 6).
-- * The version belongs to the case. An answer is set once for an entry that was drawn and is never changed or taken
--   back; the draw is the evidence that the expert looked, so it only grows.
-- * People with `case.view_content` read it; only the named expert (`focus.spot_check`, 0232) writes, as themselves.
-- * It goes with its case; the purge order is spliced in by 9013.

set role app_migrator;

create table app.focus_spot_checks (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id) on delete cascade,
  focus_version_id uuid not null references app.focus_versions (id) on delete cascade,
  seed bigint not null,
  entry_ids uuid[] not null default '{}',
  answers jsonb not null default '{}'::jsonb check (jsonb_typeof(answers) = 'object'),
  created_by uuid not null,
  created_at timestamptz not null default now(),
  answered_at timestamptz,
  unique (case_id, focus_version_id)
);
-- No foreign key on created_by: the draw outlives the person's account (as audit rows do).

create function app.focus_spot_checks_guard() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  k text;
  v jsonb;
begin
  if not exists (
    select 1 from app.focus_versions fv where fv.id = new.focus_version_id and fv.case_id = new.case_id
  ) then
    raise exception 'focus version belongs to another case' using errcode = 'check_violation';
  end if;
  for k, v in select * from jsonb_each(new.answers) loop
    if v not in ('"relevant"'::jsonb, '"not_relevant"'::jsonb) then
      raise exception 'an answer is relevant or not_relevant' using errcode = 'check_violation';
    end if;
    if not (k = any (select e::text from unnest(new.entry_ids) as e)) then
      raise exception 'that entry was not drawn' using errcode = 'check_violation';
    end if;
  end loop;
  if tg_op = 'UPDATE' then
    if new.case_id <> old.case_id or new.focus_version_id <> old.focus_version_id or new.seed <> old.seed
       or new.entry_ids <> old.entry_ids then
      raise exception 'a draw is not changed' using errcode = 'check_violation';
    end if;
    if not (new.answers @> old.answers) then
      raise exception 'an answer is not changed or taken back' using errcode = 'check_violation';
    end if;
  end if;
  return new;
end
$$;
create trigger focus_spot_checks_guard before insert or update on app.focus_spot_checks
  for each row execute function app.focus_spot_checks_guard();

alter table app.focus_spot_checks enable row level security;
revoke all on app.focus_spot_checks from app_api, app_worker;
grant select, insert on app.focus_spot_checks to app_api;
grant update (answers, answered_at) on app.focus_spot_checks to app_api;

create policy focus_spot_checks_view on app.focus_spot_checks for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy focus_spot_checks_add on app.focus_spot_checks for insert to app_api
  with check (created_by = app.current_person_id() and app.can_access_case(case_id, 'focus.spot_check'));
create policy focus_spot_checks_answer on app.focus_spot_checks for update to app_api
  using (app.can_access_case(case_id, 'focus.spot_check'))
  with check (app.can_access_case(case_id, 'focus.spot_check'));

select app.use_accessible_id_sets();

reset role;
