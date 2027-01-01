-- 9033 foundation: the one statement of which pages a person's reads open (rule 3, ninth review 3.3).
--
-- A page is open when the person has read, for this case, the source version its current words were read from. A read
-- that names no version counts only while the page's current picture is the backfilled one. A page with no current words
-- is shut.
--
-- A definer function because cases that share a bundle (ADR 0034) share its pages, whose versions one of them holds
-- (0180), which the others' row policies hide. It answers only to a person who may read the case's content, or to a
-- job on that case, and returns page ids only.

set role app_migrator;

create function app.current_read_page_ids(p_case_id uuid, p_person_id uuid, p_page_no integer default null)
  returns setof uuid
  language sql stable
  security definer
  set search_path = ''
as $$
  select p.id
    from app.cases c
    join app.pages p on p.bundle_id = c.bundle_id
    join app.page_text_versions t on t.page_id = p.id and t.superseded_at is null
   where c.id = p_case_id
     and (p_page_no is null or p.bundle_page_no = p_page_no)
     and (app.can_access_case(c.id, 'case.view_content')
          or (session_user = 'app_worker' and c.id = app.current_job_case_id()))
     and exists (
       select 1 from app.page_reads r
        where r.case_id = c.id and r.page_id = p.id and r.person_id = p_person_id
          and (r.source_version_id = t.source_version_id
               or (r.source_version_id is null and exists (
                     select 1 from app.page_source_versions v
                      where v.page_id = p.id and v.superseded_at is null and v.legacy))))
$$;
revoke all on function app.current_read_page_ids(uuid, uuid, integer) from public, anon, authenticated;
grant execute on function app.current_read_page_ids(uuid, uuid, integer) to app_api, app_worker;

reset role;
