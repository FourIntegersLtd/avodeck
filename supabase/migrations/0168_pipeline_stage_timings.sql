-- 0168 pipeline: how long each pipeline stage took (P0b, audit review "Step 0. Measure and diagnose").
--
-- * One row for every run of a stage (a resume after a pause has the same attempt, so no key joins them): pages, milliseconds, slowest page, model calls, tokens, outcome, start and end.
--   A page-batch child writes its own rows, so a run's total is the sum over its jobs.
-- * Ids, counts, milliseconds and two closed labels (`stage`, `outcome`), checked here. No free text (rule 6).
-- * `job_id` has no reference, because old job rows are cleared. Rows go with the case (purge order: 9024).
-- * The worker writes inside a job on the same case; people read with `case.view_content` and never write.

set role app_migrator;
-- Locks app.cases: give up rather than queue every case write behind this; then run it again.
set lock_timeout = '3s';

create table app.stage_timings (
  id uuid primary key default gen_random_uuid(),
  case_id uuid not null references app.cases (id) on delete cascade,
  job_id uuid not null,
  stage text not null check (stage in ('split', 'ocr', 'sort', 'duplicates', 'missing', 'embed')),
  attempt int not null check (attempt >= 0),
  pages int not null check (pages >= 0),
  ms int not null check (ms >= 0),
  slowest_page_ms int check (slowest_page_ms >= 0),
  model_calls int not null default 0 check (model_calls >= 0),
  input_tokens bigint not null default 0 check (input_tokens >= 0),
  output_tokens bigint not null default 0 check (output_tokens >= 0),
  outcome text not null check (outcome in ('ok', 'paused', 'cancelled', 'failed')),
  started_at timestamptz not null,
  finished_at timestamptz not null,
  constraint stage_timings_ends_after_it_starts check (finished_at >= started_at)
);
create index stage_timings_case_stage on app.stage_timings (case_id, stage, started_at);
create index stage_timings_job on app.stage_timings (job_id);

alter table app.stage_timings enable row level security;
revoke all on app.stage_timings from app_api, app_worker;
grant select on app.stage_timings to app_api;
grant select, insert on app.stage_timings to app_worker;

create policy stage_timings_view on app.stage_timings for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy stage_timings_job on app.stage_timings to app_worker
  using (case_id = app.current_job_case_id()) with check (case_id = app.current_job_case_id());

select app.use_accessible_id_sets();

reset lock_timeout;
reset role;
