-- 0184 pipeline: which run of the AI screening said what (fifth review C.4, fourth review D.6, ninth review 2.1).
--
-- * `focus_runs`: one immutable row saying what was asked, with what. `focus_run_events`: what happened to it, ids,
--   state codes and counts only, never a word, a word id or a fingerprint (rule 6). A run's status is computed from
--   its events, never stored. `focus_run_results`: each answer a run got, and the text version it was about; a later
--   answer about the same entry points back at it (`supersedes_id`), and the old row is not touched.
-- * All three are append-only; only the purge of a deleted case removes rows (P1a's trigger function).
-- * Entries are deleted when a page is extracted again, so `entry_id` has no foreign key.
-- * They go with their focus version, page and text version (cascade), which only that purge can do: the trigger refuses it to
--   anyone else. A later 9000-range migration (P1c) also names them in the purge order: results, events, runs, after
--   obligations.

set role app_migrator;
set lock_timeout = '3s';

create table app.focus_runs (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null,
  focus_version_id uuid not null references app.focus_versions (id) on delete cascade,
  model_id text not null,
  prompt_version text not null,
  prompt_hash text not null,
  pack_versions jsonb not null,
  max_output_tokens integer not null check (max_output_tokens > 0),
  batch_settings jsonb not null,
  code_version text,
  config_hash text not null,
  started_at timestamptz not null default clock_timestamp(),
  unique (id, case_id),
  foreign key (case_id) references app.cases (id) on delete restrict
);
create index focus_runs_case on app.focus_runs (case_id, focus_version_id, started_at);

create function app.focus_run_version_in_case() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if not exists (
    select 1 from app.focus_versions v where v.id = new.focus_version_id and v.case_id = new.case_id
  ) then
    raise exception 'the focus version is not of the case' using errcode = '23503';
  end if;
  return new;
end
$$;
revoke execute on function app.focus_run_version_in_case() from public;
create trigger focus_runs_version_in_case before insert on app.focus_runs
  for each row execute function app.focus_run_version_in_case();

create table app.focus_run_events (
  seq bigint generated always as identity primary key,
  case_id uuid not null,
  run_id uuid not null,
  kind text not null check (kind in (
    'job_joined', 'batch_dispatched', 'batch_answered', 'entry_state', 'job_left', 'run_finished')),
  job_id uuid not null,
  batch_id uuid,
  entry_id uuid,
  state text check (state in ('waiting', 'asking', 'read', 'not_read', 'not_eligible', 'stale')),
  entries integer check (entries >= 0),
  at timestamptz not null default clock_timestamp(),
  check ((kind = 'entry_state') = (entry_id is not null and state is not null)),
  foreign key (case_id) references app.cases (id) on delete restrict,
  foreign key (run_id, case_id) references app.focus_runs (id, case_id) on delete cascade
);
create index focus_run_events_run on app.focus_run_events (run_id, seq);

create table app.focus_run_results (
  id uuid primary key default gen_random_uuid(),
  seq bigint generated always as identity,
  case_id uuid not null,
  run_id uuid not null,
  entry_id uuid not null,
  page_id uuid not null references app.pages (id) on delete cascade,
  text_version_id uuid,
  batch_id uuid not null,
  status text not null check (status in ('read', 'not_read', 'not_eligible', 'stale')),
  grade text check (grade in ('clear', 'may', 'none')),
  reason_key text check (reason_key ~ '^[a-z][a-z0-9_]{0,59}$'),
  word_ids text[] not null default '{}',
  model_id text,
  supersedes_id uuid,
  at timestamptz not null default clock_timestamp(),
  unique (id, case_id),
  unique (run_id, batch_id, entry_id),
  foreign key (case_id) references app.cases (id) on delete restrict,
  foreign key (run_id, case_id) references app.focus_runs (id, case_id) on delete cascade,
  foreign key (text_version_id, page_id, case_id)
    references app.page_text_versions (id, page_id, case_id) on delete cascade,
  foreign key (supersedes_id, case_id) references app.focus_run_results (id, case_id)
);
create index focus_run_results_entry on app.focus_run_results (case_id, entry_id, seq);
create trigger focus_run_results_page_in_case before insert on app.focus_run_results
  for each row execute function app.page_in_case();

create trigger focus_runs_append_only before update or delete on app.focus_runs
  for each row execute function app.page_review_append_only();
create trigger focus_run_events_append_only before update or delete on app.focus_run_events
  for each row execute function app.page_review_append_only();
create trigger focus_run_results_append_only before update or delete on app.focus_run_results
  for each row execute function app.page_review_append_only();

alter table app.focus_runs enable row level security;
alter table app.focus_run_events enable row level security;
alter table app.focus_run_results enable row level security;
revoke all on app.focus_runs, app.focus_run_events, app.focus_run_results from app_api, app_worker;
grant select on app.focus_runs, app.focus_run_events, app.focus_run_results to app_api, app_worker;
grant insert on app.focus_runs, app.focus_run_events, app.focus_run_results to app_worker;

create policy focus_runs_view on app.focus_runs for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content')));
create policy focus_runs_job on app.focus_runs to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());
create policy focus_run_events_view on app.focus_run_events for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content')));
create policy focus_run_events_job on app.focus_run_events to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());
-- Grades and word ids, as in `focus_ai_reads`: content.
create policy focus_run_results_view on app.focus_run_results for select to app_api
  using (case_id in (select app.accessible_case_ids('case.view_content')));
create policy focus_run_results_job on app.focus_run_results to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

alter table app.page_review_obligations add constraint page_review_obligations_run_fk
  foreign key (run_id, case_id) references app.focus_runs (id, case_id) on delete restrict;

reset lock_timeout;
reset role;
