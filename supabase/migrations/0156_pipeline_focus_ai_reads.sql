-- 0156 pipeline: what the AI read (T-07d) answered about each entry no other search raised (decision 0048,
-- architecture 4.1, 6.3 and 7).
--
-- * One row per entry and version. `read`: the model answered, with one of three grades, the reason and the words it
--   rests on. `not_read`: there was no usable answer; no grade, so it can never be taken for an entry with no link.
-- * The lowest grade is kept as a record and never shown; it changes no pile. The two upper grades also have a row in
--   `entry_focus_raises`, which is what the reader and the report use.
-- * Ids and closed keys only, never the words (rule 6). `model_id`, `prompt_version`, `batch_id` and `job_id` say
--   which call an answer came from; `job_id` has no reference, because old job rows are cleared.
-- * An entry whose place on the page changes loses its answers: they were about other words.
-- * The worker writes inside a job on the same case; people read with `case.view_content` and never write.
-- * It also registers the job kind that writes them, `read_focus_entries`.
--
-- The purge order is spliced in by 9022.

set role app_migrator;

create table app.focus_ai_reads (
  id uuid primary key default gen_random_uuid(),
  entry_id uuid not null references app.record_entries (id) on delete cascade,
  case_id uuid not null references app.cases (id) on delete cascade,
  focus_version_id uuid not null references app.focus_versions (id) on delete cascade,
  status text not null check (status in ('read', 'not_read')),
  grade text check (grade in ('clear', 'may', 'none')),
  reason_key text check (reason_key ~ '^[a-z][a-z0-9_]{0,59}$'),
  word_ids text[] not null default '{}',
  model_id text,
  prompt_version text not null,
  batch_id uuid not null,
  job_id uuid not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (entry_id, focus_version_id),
  constraint focus_ai_reads_read_has_a_grade check ((status = 'read') = (grade is not null)),
  constraint focus_ai_reads_read_names_the_model check (status <> 'read' or model_id is not null),
  constraint focus_ai_reads_link_says_why check (
    case when grade in ('clear', 'may') then reason_key is not null and cardinality(word_ids) > 0
         else reason_key is null and cardinality(word_ids) = 0 end
  )
);
create index focus_ai_reads_case_version on app.focus_ai_reads (case_id, focus_version_id);

create trigger focus_ai_reads_same_case before insert or update on app.focus_ai_reads
  for each row execute function app.entry_focus_scores_same_case();

create function app.focus_ai_reads_drop_stale() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  delete from app.focus_ai_reads where entry_id = new.id;
  return null;
end
$$;
revoke execute on function app.focus_ai_reads_drop_stale() from public;

create trigger record_entries_drop_stale_ai_read after update of page_id, first_n, last_n on app.record_entries
  for each row
  when ((old.page_id, old.first_n, old.last_n) is distinct from (new.page_id, new.first_n, new.last_n))
  execute function app.focus_ai_reads_drop_stale();

alter table app.focus_ai_reads enable row level security;
revoke all on app.focus_ai_reads from app_api, app_worker;
grant select on app.focus_ai_reads to app_api;
grant select, insert, update on app.focus_ai_reads to app_worker;

create policy focus_ai_reads_view on app.focus_ai_reads for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy focus_ai_reads_job on app.focus_ai_reads to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

insert into app.job_kind_actions (kind, action, interactive) values
  ('read_focus_entries', 'page.read', false);

select app.use_accessible_id_sets();

reset role;
