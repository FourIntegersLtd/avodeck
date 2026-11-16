-- 0148 pipeline: the pile each record entry sits in for one confirmed focus (decision 0039, architecture 4.1).
--
-- * `entry_focus_scores`: one row per (entry, focus version). `band` is one of match, possible, always, unreadable,
--   none; `score` a number for ordering inside a pile; `matched` a list of {term_id, page_id, word_ids}. It holds ids
--   and numbers only, never the words of a page (rule 6): the words are found again from the page.
-- * An entry belongs to the bundle of the case the row names, and the version to that case.
-- * The worker writes inside a job on the same case (the `score_focus` job); people read with `case.view_content`
--   and never write.
-- * job kind `score_focus`: bulk, needs `page.read`.
--
-- The purge order is spliced in by 9012, after every other replacement of the function.

set role app_migrator;

create table app.entry_focus_scores (
  id uuid primary key default gen_random_uuid(),
  entry_id uuid not null references app.record_entries (id) on delete cascade,
  case_id uuid not null references app.cases (id) on delete cascade,
  focus_version_id uuid not null references app.focus_versions (id) on delete cascade,
  band text not null check (band in ('match', 'possible', 'always', 'unreadable', 'none')),
  score real not null default 0,
  matched jsonb not null default '[]'::jsonb check (jsonb_typeof(matched) = 'array'),
  created_at timestamptz not null default now(),
  unique (entry_id, focus_version_id)
);
create index entry_focus_scores_case_version on app.entry_focus_scores (case_id, focus_version_id, band);

create function app.entry_focus_scores_same_case() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if not exists (
    select 1
      from app.record_entries e
      join app.cases c on c.bundle_id = e.bundle_id
     where e.id = new.entry_id and c.id = new.case_id
  ) then
    raise exception 'entry belongs to another case' using errcode = 'check_violation';
  end if;
  if not exists (
    select 1 from app.focus_versions v where v.id = new.focus_version_id and v.case_id = new.case_id
  ) then
    raise exception 'focus version belongs to another case' using errcode = 'check_violation';
  end if;
  return new;
end
$$;

create trigger entry_focus_scores_same_case before insert or update on app.entry_focus_scores
  for each row execute function app.entry_focus_scores_same_case();

alter table app.entry_focus_scores enable row level security;
revoke all on app.entry_focus_scores from app_api, app_worker;
grant select on app.entry_focus_scores to app_api;
grant select, insert, update on app.entry_focus_scores to app_worker;

create policy entry_focus_scores_view on app.entry_focus_scores for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy entry_focus_scores_job on app.entry_focus_scores to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

insert into app.job_kind_actions (kind, action, interactive) values
  ('score_focus', 'page.read', false);

select app.use_accessible_id_sets();

reset role;
