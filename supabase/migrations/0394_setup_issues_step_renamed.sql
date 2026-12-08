-- 0394 setup (slice C): a letter whose issues pass never actually ran still awaits its issues (decision 0039, amended).
-- Before the expert's choice existed, the reading job recorded the `save_issues_<n>` step even while focused review
-- was off, though it asked for no issues. The flag was off everywhere, so every existing letter has that step
-- recorded with no issues, and 0392's `setup_issues_awaited` read it as done. The issues pass now records its step
-- as `save_focus_issues_<n>` (only when it truly runs), and this function reads that name, so the old records no
-- longer count. A letter whose pass really ran under the old name is asked once more; that is safe (an issue the
-- case already has is never made twice, a removed one stays removed). No `job_steps` row is deleted or changed.

set role app_migrator;

create or replace function app.setup_issues_awaited(p_case_id uuid) returns boolean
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
                          where s.case_id = v.case_id and s.step = 'save_focus_issues_' || v.version_no)
    )
$$;

reset role;
