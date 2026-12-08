-- 0079 foundation: confirmed versions of a case's focus (decision 0039).
--
-- When the expert confirms the issues and terms, a version is recorded: 1, 2, 3 ... per case, with a snapshot
-- ({"issues": [{id, number, text}], "terms": [{id, issue_id, term, pack_topic_key}]}) of what was confirmed and who
-- confirmed it. A version is append-only: the database refuses any change, and a delete except while the case is
-- being purged (0075). The named expert records one (`question.confirm`); the worker only reads. Rule 9.

set role app_migrator;

create table app.focus_versions (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id) on delete cascade,
  version integer not null check (version > 0),
  snapshot jsonb not null check (jsonb_typeof(snapshot) = 'object'),
  confirmed_by uuid not null,
  created_at timestamptz not null default now(),
  unique (case_id, version)
);
-- No foreign key on confirmed_by: a confirmed version outlives the person's account (as audit rows do).

-- The newest version number of a case, read regardless of who asks (it is only a number), so that a refusal to
-- write is always row-level security's and never a wrong-number message for someone who cannot see the case.
create function app.focus_newest_version(p_case_id uuid) returns integer
  language sql
  stable
  security definer
  set search_path = ''
as $$
  select coalesce(max(v.version), 0) from app.focus_versions v where v.case_id = p_case_id
$$;

create function app.focus_versions_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    perform pg_advisory_xact_lock(hashtextextended('focus_versions:' || new.case_id::text, 0));
    if new.version <> app.focus_newest_version(new.case_id) + 1 then
      perform app.refuse('a focus version is numbered one after the last');
    end if;
    return new;
  end if;
  if tg_op = 'DELETE' and app.case_is_purging(old.case_id) then
    return old;
  end if;
  perform app.refuse('a confirmed focus version never changes');
  return null;
end
$$;

create trigger focus_versions_guard before insert or update or delete on app.focus_versions
  for each row execute function app.focus_versions_guard();

alter table app.focus_versions enable row level security;
revoke all on app.focus_versions from app_api, app_worker;
grant select, insert on app.focus_versions to app_api;
grant select on app.focus_versions to app_worker;

create policy focus_versions_view on app.focus_versions for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy focus_versions_add on app.focus_versions for insert to app_api
  with check (app.can_access_case(case_id, 'question.confirm'));
create policy focus_versions_job on app.focus_versions for select to app_worker
  using (case_id = app.current_job_case_id());

select app.use_accessible_id_sets();

reset role;
