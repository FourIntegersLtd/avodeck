-- 0183 pipeline: what focused review's screening took (sixth review D.1, ninth review 6.1 to 6.3). Numbers only: no
-- column can hold a word, a word id, a prompt or an answer (rule 6).
--
-- * `focus_job_marks`: one row per `read_focus_entries` job, each mark written once (`coalesce`). A rerun is a new
--   job, so a new row. `core_graded_at` has no writer yet: core grading does not exist.
-- * `focus_batch_usage`: one row per batch asked. Null means not measured, never zero: tokens (the estimate too) when no answer
--   was recorded, `thinking_tokens` while the model clients report none.
-- * Neither table has a `case_id`: they hang off `app.jobs`, and go with the job when a case is purged (cascade).
-- * The worker writes inside a job on the same case; people read with `case.view_content` and never write.

set role app_migrator;

create table app.focus_job_marks (
  job_id uuid primary key references app.jobs (id) on delete cascade,
  sorted_at timestamptz,
  first_ai_answer_at timestamptz,
  screened_at timestamptz,
  core_graded_at timestamptz,
  created_at timestamptz not null default now()
);

create table app.focus_batch_usage (
  id uuid primary key default gen_random_uuid(),
  job_id uuid not null references app.jobs (id) on delete cascade,
  batch_id uuid not null,
  entries integer not null check (entries > 0),
  issues integer not null check (issues > 0),
  calls integer not null check (calls >= 0),
  input_tokens integer check (input_tokens >= 0),
  output_tokens integer check (output_tokens >= 0),
  thinking_tokens integer check (thinking_tokens >= 0),
  estimated_input_tokens integer check (estimated_input_tokens >= 0),
  limiter_wait_ms integer not null check (limiter_wait_ms >= 0),
  rate_limited integer not null check (rate_limited >= 0),
  wall_ms integer not null check (wall_ms >= 0),
  at timestamptz not null default now()
);
create index focus_batch_usage_job on app.focus_batch_usage (job_id);

alter table app.focus_job_marks enable row level security;
alter table app.focus_batch_usage enable row level security;
revoke all on app.focus_job_marks, app.focus_batch_usage from app_api, app_worker;
grant select on app.focus_job_marks, app.focus_batch_usage to app_api;
grant select, insert, update on app.focus_job_marks to app_worker;
grant select, insert on app.focus_batch_usage to app_worker;

create policy focus_job_marks_view on app.focus_job_marks for select to app_api
  using (exists (select 1 from app.jobs j where j.id = job_id and app.can_access_case(j.case_id, 'case.view_content')));
create policy focus_job_marks_job on app.focus_job_marks to app_worker
  using (exists (select 1 from app.jobs j where j.id = job_id and j.case_id = app.current_job_case_id()))
  with check (exists (select 1 from app.jobs j where j.id = job_id and j.case_id = app.current_job_case_id()));

create policy focus_batch_usage_view on app.focus_batch_usage for select to app_api
  using (exists (select 1 from app.jobs j where j.id = job_id and app.can_access_case(j.case_id, 'case.view_content')));
create policy focus_batch_usage_job on app.focus_batch_usage to app_worker
  using (exists (select 1 from app.jobs j where j.id = job_id and j.case_id = app.current_job_case_id()))
  with check (exists (select 1 from app.jobs j where j.id = job_id and j.case_id = app.current_job_case_id()));

select app.use_accessible_id_sets();

reset role;
