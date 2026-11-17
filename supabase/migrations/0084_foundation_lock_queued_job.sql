-- 0084 foundation: a request can lock the queued job it is about to reuse (decision 0039, scoring a newly confirmed focus).
--
-- A second confirm reuses the case's queued `score_focus` job instead of queuing another, because a job still queued
-- reads the newest version when it starts. If the worker claims that job before the confirm commits, the handler
-- cannot see the new version and the version is never scored. The request must therefore hold the job row's lock until
-- it commits, so the worker's claim (`update ... where status = 'queued'`) waits and then reads the new version.
-- `app_api` can only select from `app.jobs` (no update policy), so `select ... for update` as that role locks nothing.
-- This function (security definer, as `app.enqueue_job`) locks the row for the caller who may make that kind of job
-- (the case action the kind needs, rule 9) and returns its id; nothing for anyone else.

set role app_migrator;

create function app.lock_queued_job(p_case_id uuid, p_kind text) returns uuid
  language plpgsql
  security definer
  set search_path = pg_catalog
as $$
declare
  v_action text;
  v_id uuid;
begin
  select a.action into v_action from app.job_kind_actions a where a.kind = p_kind;
  v_action := coalesce(v_action, 'case.upload');
  if not (coalesce(app.current_job_case_id() = p_case_id, false)
          or coalesce(app.can_access_case(p_case_id, v_action), false)) then
    return null;
  end if;
  select j.id into v_id from app.jobs j
   where j.case_id = p_case_id and j.kind = p_kind and j.status = 'queued'
   order by j.created_at limit 1 for update;
  return v_id;
end
$$;

revoke execute on function app.lock_queued_job(uuid, text) from public, app_api, app_worker;
grant execute on function app.lock_queued_job(uuid, text) to app_api, app_worker;

reset role;
