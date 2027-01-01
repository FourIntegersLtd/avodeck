-- 0623 report (slice F, ADR 0050 section 4): the processing revision and manifest hash the final check ran on, and
-- the manifest a version was signed with: one row for each page. Page ids, states, counts and short codes only,
-- never page text (rule 6); a limitation in the expert's words stays sealed in slice B's table.

set role app_migrator;
set lock_timeout = '3s';

-- Null for a run made while `PIPELINE_PROGRESSIVE_READY` was off.
alter table app.final_check_runs
  add column processing_revision integer,
  add column manifest_hash text;

create table app.report_page_manifests (
  report_version_id uuid primary key references app.report_versions (id) on delete cascade,
  case_id uuid not null references app.cases (id) on delete cascade,
  revision_number integer not null check (revision_number >= 0),
  manifest_hash text not null check (manifest_hash ~ '^[0-9a-f]{64}$'),
  manifest_rows jsonb not null check (jsonb_typeof(manifest_rows) = 'array'),
  at timestamptz not null default now()
);
create index report_page_manifests_case on app.report_page_manifests (case_id);

-- Written with the signature, while the version is still a draft; never changed (rule 8).
create trigger report_page_manifests_on_draft before insert on app.report_page_manifests
  for each row execute function app.report_rows_on_draft();
create trigger report_page_manifests_append_only before update or delete on app.report_page_manifests
  for each row execute function app.append_only_log();

alter table app.report_page_manifests enable row level security;
revoke all on app.report_page_manifests from public, app_api, app_worker;
grant select, insert on app.report_page_manifests to app_api;
grant select on app.report_page_manifests to app_worker;
create policy report_page_manifests_view on app.report_page_manifests for select to app_api
  using (app.can_access_case(case_id, 'case.view_content'));
create policy report_page_manifests_add on app.report_page_manifests for insert to app_api
  with check (app.can_access_case(case_id, 'report.sign'));
create policy report_page_manifests_job on app.report_page_manifests for select to app_worker
  using (case_id = app.current_job_case_id());

select app.use_accessible_id_sets();

reset lock_timeout;
reset role;
