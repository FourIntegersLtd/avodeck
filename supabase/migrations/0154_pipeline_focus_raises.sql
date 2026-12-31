-- 0154 pipeline: the must-read core, every raise of every search, and the record that each search ran
-- (decision 0048, architecture 4.1 and 7).
--
-- * `entry_focus_scores.core` and `core_reason`: whether the entry must be read whatever the searches find, and the
--   first reason that applies (its date is in the version's period, it has no date, or the pack always shows its kind
--   or its source). Kept apart from `band`, so a word match never erases it. A row written before this migration reads
--   as not in the core: sort the case again to fill it.
-- * `entry_focus_raises`: one row per entry, search and place found. A row can only raise an entry; there is no column
--   that could lower one. `mention` says the words read as absent, past or about the family; such a row still counts.
--   Ids and closed keys only, never the words (rule 6). `term_id` has no reference: it is an id inside the version's
--   frozen snapshot, and the term's own row may go.
-- * `focus_route_runs`: one row per version and search, with how many entries it looked at, raised and could not look
--   at, and the packs and rules it ran under. A search that failed says so here.
-- * The checks repeat `EntryRaise` and `RouteRun` in api/app/core/contracts/focus.py.
-- * The worker writes inside a job on the same case; people read with `case.view_content` and never write. The worker
--   may delete raises, because a search that runs again replaces its own; it can never delete a run record.
--
-- The purge order is spliced in by 9020.

set role app_migrator;

alter table app.entry_focus_scores
  add column core boolean not null default false,
  add column core_reason text check (core_reason in ('period', 'undated', 'kind', 'source')),
  add constraint entry_focus_scores_core_has_a_reason check (core = (core_reason is not null));

create table app.entry_focus_raises (
  id uuid primary key default gen_random_uuid(),
  entry_id uuid not null references app.record_entries (id) on delete cascade,
  case_id uuid not null references app.cases (id) on delete cascade,
  focus_version_id uuid not null references app.focus_versions (id) on delete cascade,
  route text not null check (route in ('words', 'meaning', 'codes', 'rules', 'ai_read')),
  reason_key text check (reason_key ~ '^[a-z][a-z0-9_]{0,59}$'),
  mention text check (mention in ('negated', 'historical', 'family')),
  term_id uuid,
  word_ids text[] not null default '{}',
  model_id text,
  prompt_version text,
  created_at timestamptz not null default now(),
  constraint entry_focus_raises_words_name_a_term check (route <> 'words' or term_id is not null),
  constraint entry_focus_raises_others_name_a_reason check (route = 'words' or reason_key is not null),
  constraint entry_focus_raises_cite_words
    check (route not in ('words', 'codes', 'ai_read') or cardinality(word_ids) > 0),
  constraint entry_focus_raises_ai_names_model_and_prompt
    check (route <> 'ai_read' or (model_id is not null and prompt_version is not null)),
  constraint entry_focus_raises_once_per_place
    unique nulls not distinct (entry_id, focus_version_id, route, term_id, reason_key, word_ids)
);
create index entry_focus_raises_case_version on app.entry_focus_raises (case_id, focus_version_id, route);

create trigger entry_focus_raises_same_case before insert or update on app.entry_focus_raises
  for each row execute function app.entry_focus_scores_same_case();

create table app.focus_route_runs (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id) on delete cascade,
  focus_version_id uuid not null references app.focus_versions (id) on delete cascade,
  route text not null check (route in ('words', 'meaning', 'codes', 'rules', 'ai_read')),
  status text not null check (status in ('ran', 'partial', 'failed', 'off')),
  considered integer not null default 0 check (considered >= 0),
  raised integer not null default 0 check (raised >= 0),
  not_covered integer not null default 0 check (not_covered >= 0),
  pack_versions jsonb not null check (jsonb_typeof(pack_versions) = 'object'),
  rule_set integer not null check (rule_set >= 1),
  started_at timestamptz not null,
  finished_at timestamptz not null,
  created_at timestamptz not null default now(),
  unique (focus_version_id, route),
  constraint focus_route_runs_ran_covers_all check (status <> 'ran' or not_covered = 0),
  constraint focus_route_runs_off_looked_at_nothing check (status <> 'off' or (considered = 0 and raised = 0)),
  constraint focus_route_runs_raised_were_considered check (raised <= considered),
  constraint focus_route_runs_ends_after_it_starts check (finished_at >= started_at)
);
create index focus_route_runs_case on app.focus_route_runs (case_id);

create function app.focus_route_runs_same_case() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if not exists (
    select 1 from app.focus_versions v where v.id = new.focus_version_id and v.case_id = new.case_id
  ) then
    raise exception 'focus version belongs to another case' using errcode = 'check_violation';
  end if;
  return new;
end
$$;

create trigger focus_route_runs_same_case before insert or update on app.focus_route_runs
  for each row execute function app.focus_route_runs_same_case();

alter table app.entry_focus_raises enable row level security;
alter table app.focus_route_runs enable row level security;
revoke all on app.entry_focus_raises, app.focus_route_runs from app_api, app_worker;
grant select on app.entry_focus_raises, app.focus_route_runs to app_api;
grant select, insert, delete on app.entry_focus_raises to app_worker;
grant select, insert, update on app.focus_route_runs to app_worker;

create policy entry_focus_raises_view on app.entry_focus_raises for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy entry_focus_raises_job on app.entry_focus_raises to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());
create policy focus_route_runs_view on app.focus_route_runs for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy focus_route_runs_job on app.focus_route_runs to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

select app.use_accessible_id_sets();

reset role;
