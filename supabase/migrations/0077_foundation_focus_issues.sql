-- 0077 foundation: the issues in play for a case (decision 0039, focused review).
--
-- An issue is a question the expert must answer, found in the letter of instruction (`letter`, with the word ids it
-- was read from) or added by the expert (`expert`). The words are kept exactly as found (`text_verbatim`); the
-- expert may tidy them (`confirmed_text`), never replace them. Status follows state-machines.md: suggested,
-- confirmed, edited, removed; a removed issue can come back, so nothing is deleted. An issue the expert adds starts
-- confirmed. Only the named expert writes them (`question.confirm`); anyone who can see the case's content reads
-- them; the worker may suggest inside its job's case. Rule 9.

set role app_migrator;

create table app.focus_issues (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id) on delete cascade,
  number integer not null check (number > 0),
  text_verbatim text not null check (btrim(text_verbatim) <> ''),
  source_word_ids text[] not null default '{}',
  origin text not null check (origin in ('letter', 'ai', 'expert')),
  status text not null default 'suggested' check (status in ('suggested', 'confirmed', 'edited', 'removed')),
  confirmed_text text,
  version integer not null default 1,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (case_id, number),
  unique (case_id, id),
  check (origin = 'expert' or cardinality(source_word_ids) > 0)
);

create function app.focus_issues_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    if new.origin = 'expert' then
      new.status := 'confirmed';
    elsif new.status <> 'suggested' then
      perform app.refuse('a suggested issue starts suggested');
    end if;
    new.version := 1;
    return new;
  end if;
  if new.case_id is distinct from old.case_id or new.text_verbatim is distinct from old.text_verbatim
     or new.origin is distinct from old.origin or new.number is distinct from old.number
     or new.source_word_ids is distinct from old.source_word_ids then
    perform app.refuse('an issue keeps its exact words and its place');
  end if;
  if new.status is distinct from old.status and (old.status, new.status) not in (
       ('suggested', 'confirmed'), ('suggested', 'edited'), ('suggested', 'removed'),
       ('confirmed', 'edited'), ('confirmed', 'removed'), ('edited', 'removed'),
       ('removed', 'confirmed'), ('removed', 'edited')) then
    perform app.refuse(format('issue status cannot change from %s to %s', old.status, new.status));
  end if;
  new.version := old.version + 1;
  new.updated_at := now();
  return new;
end
$$;

create trigger focus_issues_guard before insert or update on app.focus_issues
  for each row execute function app.focus_issues_guard();

alter table app.focus_issues enable row level security;
revoke delete, truncate on app.focus_issues from app_api, app_worker;

create policy focus_issues_view on app.focus_issues for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy focus_issues_add on app.focus_issues for insert to app_api
  with check (app.can_access_case(case_id, 'question.confirm'));
create policy focus_issues_change on app.focus_issues for update to app_api
  using (app.can_access_case(case_id, 'question.confirm'))
  with check (app.can_access_case(case_id, 'question.confirm'));
create policy focus_issues_job on app.focus_issues to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

select app.use_accessible_id_sets();

reset role;
