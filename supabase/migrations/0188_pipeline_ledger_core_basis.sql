-- 0188 pipeline: a case is reconciled only under the answer to "what is core" that holds now (follows 0187). A case
-- reconciled with focused review off owes no core page, so switching it on must not leave its ledger trusted.
--
-- * `core_basis`: what the last reconciliation worked core out under (`core/contracts/focus.core_basis`): `off`,
--   `on:<focus version>:<the pack's always-core rules>`, or `unset:<focus version>:` (on, with no period). NULL is not
--   known, so it is never trusted: every row from before this is NULL and is reconciled again.
-- * `core_code_version`: the release that worked it out. The pack rules change only with a release.
-- * `app.pipeline_focus_on` answers `on_for_case` for housekeeping, which runs for no one case.
-- * `app.pipeline_queue_review_reconcile` also queues a case whose ledger no longer holds: not known, switched on or
--   off, a newer confirmed focus, or (focused only) a new release. A case with no period set is queued once for each
--   such change and no more.

set role app_migrator;
set lock_timeout = '3s';

alter table app.case_review_ledgers add column core_basis text, add column core_code_version text;

create function app.pipeline_focus_on(p_case_id uuid) returns boolean
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  v_was text := current_setting('app.job_case_id', true);
  v_on boolean;
begin
  perform set_config('app.job_case_id', p_case_id::text, true);
  v_on := app.case_expert_flag(p_case_id, 'focus_filter') and coalesce(
    (select c.enabled from app.focus_case_choices c where c.case_id = p_case_id),
    app.case_expert_focus_default(p_case_id));
  perform set_config('app.job_case_id', coalesce(v_was, ''), true);
  return v_on;
end
$$;
revoke execute on function app.pipeline_focus_on(uuid) from public, app_api, app_worker;

create or replace function app.pipeline_queue_review_reconcile(p_queue text, p_code_version text) returns integer
  language plpgsql
  security definer
  set search_path = procrastinate, pg_catalog
as $$
declare
  r record;
  v_job uuid;
  v_count integer := 0;
begin
  for r in
    select l.case_id, c.on_hold from app.case_review_ledgers l
      join app.cases c on c.id = l.case_id and c.status <> 'deleted'
     where (l.initialised_at is null and not exists (
             select 1 from app.jobs j
              where j.case_id = l.case_id
                and (j.kind = 'reconcile_review' and not (c.on_hold and (j.status = 'paused' or j.error_code is not distinct from 'case_on_hold'))
                     or j.kind = 'compare_copies' and not c.on_hold)
                and j.created_at >= l.updated_at))
        or exists (
             select 1 from app.jobs s
              where s.case_id = l.case_id and s.id is distinct from l.reconciled_job_id
                and (s.status = 'failed' and s.kind in ('process_bundle', 'process_pages', 'reprocess_case',
                       'retry_unread_pages', 'extract_entries', 'score_focus')
                  or s.status = 'done' and s.kind = 'score_focus')
                and s.finished_at > l.updated_at and not exists (
                  select 1 from app.jobs j
                   where j.case_id = l.case_id
                     and (j.kind = 'reconcile_review' and not (c.on_hold and (j.status = 'paused' or j.error_code is not distinct from 'case_on_hold'))
                     or j.kind = 'compare_copies' and not c.on_hold)
                     and j.created_at >= s.finished_at))
        or (l.initialised_at is not null
             and (l.core_basis is null
               or (l.core_basis = 'off') = app.pipeline_focus_on(l.case_id)
               or l.core_basis <> 'off' and (
                    l.core_code_version is distinct from p_code_version
                    or split_part(l.core_basis, ':', 2) is distinct from coalesce((
                         select v.id::text from app.focus_versions v where v.case_id = l.case_id
                          order by v.version desc limit 1), '')))
             and not exists (
               select 1 from app.jobs j
                where j.case_id = l.case_id
                  and (j.status in ('queued', 'running') and not (c.on_hold and j.error_code is not distinct from 'case_on_hold')
                         and j.kind in ('compare_copies', 'reconcile_review', 'process_bundle', 'process_pages',
                           'reprocess_case', 'retry_unread_pages', 'extract_entries', 'score_focus')  -- a sort queues it itself, below
                    or j.status in ('failed', 'paused') and j.created_at >= l.updated_at
                         and j.kind = case when c.on_hold then 'reconcile_review' else 'compare_copies' end)))
     for update of l skip locked
  loop
    insert into app.jobs (case_id, kind, priority, code_version)
      values (r.case_id, case when r.on_hold then 'reconcile_review' else 'compare_copies' end, 0, p_code_version)
      returning id into v_job;
    perform procrastinate_defer_jobs_v1(array[row(
      p_queue, 'run_job', 0, 'case:' || r.case_id::text, null,
      jsonb_build_object('job_id', v_job, 'case_id', r.case_id), null
    )::procrastinate_job_to_defer_v1]);
    v_count := v_count + 1;
  end loop;
  return v_count;
end
$$;

reset lock_timeout;
reset role;
