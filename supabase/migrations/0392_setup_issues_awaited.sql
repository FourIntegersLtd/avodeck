-- 0392 setup (slice C): does a letter that was read for its questions still wait for its issues? (decision 0039,
-- amended: the expert's choice for focused review).
-- A letter read while focused review was off for the case has its questions but never had its issues asked: the
-- reading job does not record the `save_issues_<n>` step while it is off. The request that switches the case on
-- (and the issues screen's `reading`) must know whether such a letter exists, and `app.job_steps` is the worker's
-- alone (migration 0007 revokes it from `app_api`). This function (security definer, as `app.lock_queued_job`)
-- answers only that yes or no, only for someone who may see the case's content (rule 9); it names nothing and
-- writes nothing.

set role app_migrator;

create function app.setup_issues_awaited(p_case_id uuid) returns boolean
  language sql
  stable
  security definer
  set search_path = pg_catalog
as $$
  select coalesce(app.can_access_case(p_case_id, 'case.view_content'), false)
    and exists (
      select 1
        from app.instruction_versions v
        join app.documents d on d.id = v.document_id
       where v.case_id = p_case_id and v.kind <> 'oral' and d.storage_path is not null
         and exists (select 1 from app.instruction_extractions e where e.instruction_version_id = v.id)
         and not exists (select 1 from app.job_steps s
                          where s.case_id = v.case_id and s.step = 'save_issues_' || v.version_no)
    )
$$;

revoke execute on function app.setup_issues_awaited(uuid) from public, app_api, app_worker;
grant execute on function app.setup_issues_awaited(uuid) to app_api, app_worker;

reset role;
