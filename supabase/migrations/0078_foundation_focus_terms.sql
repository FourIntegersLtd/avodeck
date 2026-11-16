-- 0078 foundation: the words that find an issue in the records (decision 0039).
--
-- A term is a word or phrase for one issue: from the case's pack (`pack`, naming its topic), suggested by the AI
-- (`ai`, a later flag) or the expert's own (`expert`, starts accepted). Status follows state-machines.md:
-- suggested, accepted, removed; a removed term can come back. Terms keep their words, issue and origin, and sit on
-- an issue of their own case (composite key). Nothing is deleted. Access as the issues (0077).

set role app_migrator;

create table app.focus_terms (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id) on delete cascade,
  issue_id uuid not null,
  term text not null check (btrim(term) <> ''),
  origin text not null check (origin in ('pack', 'ai', 'expert')),
  pack_topic_key text check (pack_topic_key ~ '^[a-z][a-z0-9_]{0,59}$'),
  status text not null default 'suggested' check (status in ('suggested', 'accepted', 'removed')),
  version integer not null default 1,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  foreign key (case_id, issue_id) references app.focus_issues (case_id, id),
  check ((origin = 'pack') = (pack_topic_key is not null))
);
create unique index focus_terms_issue_term on app.focus_terms (issue_id, lower(term));
create index focus_terms_case on app.focus_terms (case_id, issue_id);

create function app.focus_terms_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    if new.origin = 'expert' then
      new.status := 'accepted';
    elsif new.status <> 'suggested' then
      perform app.refuse('a suggested term starts suggested');
    end if;
    new.version := 1;
    return new;
  end if;
  if new.case_id is distinct from old.case_id or new.issue_id is distinct from old.issue_id
     or new.term is distinct from old.term or new.origin is distinct from old.origin
     or new.pack_topic_key is distinct from old.pack_topic_key then
    perform app.refuse('a term keeps its words, its issue and where it came from');
  end if;
  if new.status is distinct from old.status and (old.status, new.status) not in (
       ('suggested', 'accepted'), ('suggested', 'removed'), ('accepted', 'removed'), ('removed', 'accepted')) then
    perform app.refuse(format('term status cannot change from %s to %s', old.status, new.status));
  end if;
  new.version := old.version + 1;
  new.updated_at := now();
  return new;
end
$$;

create trigger focus_terms_guard before insert or update on app.focus_terms
  for each row execute function app.focus_terms_guard();

alter table app.focus_terms enable row level security;
revoke delete, truncate on app.focus_terms from app_api, app_worker;

create policy focus_terms_view on app.focus_terms for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy focus_terms_add on app.focus_terms for insert to app_api
  with check (app.can_access_case(case_id, 'question.confirm'));
create policy focus_terms_change on app.focus_terms for update to app_api
  using (app.can_access_case(case_id, 'question.confirm'))
  with check (app.can_access_case(case_id, 'question.confirm'));
create policy focus_terms_job on app.focus_terms to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

select app.use_accessible_id_sets();

reset role;
