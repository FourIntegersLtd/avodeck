-- Down for 0394 setup: the function reads the old step name again (as in 0392).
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
                          where s.case_id = v.case_id and s.step = 'save_issues_' || v.version_no)
    )
$$;

reset role;
