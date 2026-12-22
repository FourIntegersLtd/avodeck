-- 0149 pipeline: a case never stays in `draft` or `processing` once its bundle job has nothing left to do
-- (state-machines.md, Case). The job itself moves a case to `active` when it gets through every step; this
-- sweep covers the ways it can end without doing that (failed, stopped, over the allowance) and cases left
-- behind before the move existed. A pause the worker resumes by itself is still work. Ids and codes only.

set role app_migrator;

create function app.pipeline_settle_cases(p_resumable text[])
  returns integer
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  r record;
  v_count integer := 0;
begin
  for r in
    select c.id, c.status
      from app.cases c
      join lateral (
        select j.status from app.jobs j
         where j.case_id = c.id
           and j.kind in ('scan_document', 'process_bundle', 'process_pages', 'reprocess_case')
         order by j.created_at desc, j.id desc
         limit 1
      ) latest on true
     where c.status in ('draft', 'processing')
       and not exists (
         select 1 from app.jobs j
          where j.case_id = c.id
            and j.kind in ('scan_document', 'process_bundle', 'process_pages', 'reprocess_case')
            and (j.status in ('queued', 'running') or (j.status = 'paused' and j.error_code = any (p_resumable)))
       )
       -- With no pages, only a press of "Prepare" that has finished or failed opens the case: there is something
       -- to tell the expert. A stopped or paused one stays where it can be started again.
       and (
         exists (select 1 from app.pages p where p.bundle_id = c.bundle_id)
         or (c.status = 'processing' and latest.status in ('done', 'failed'))
       )
     for update of c skip locked
  loop
    if r.status = 'draft' then
      update app.cases set status = 'processing' where id = r.id;
    end if;
    update app.cases set status = 'active' where id = r.id;
    v_count := v_count + 1;
  end loop;
  return v_count;
end
$$;
revoke execute on function app.pipeline_settle_cases(text[]) from public, app_api, app_worker;
grant execute on function app.pipeline_settle_cases(text[]) to app_worker;

reset role;
