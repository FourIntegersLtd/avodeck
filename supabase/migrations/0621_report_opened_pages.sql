-- 0621 report (slice F): the pages a person opened, for the check that "What I reviewed" still stands (ROUGH-019).
--
-- The SELECT policy of `app.page_pictures_served` (0233) works out access again for every row: one for each page the
-- expert has opened, so about 900 on a long case, each time the last final check is shown and twice when a report is
-- signed. This function decides access once, by the policy's own rule (the person's own rows, and
-- `case.view_content` on the case), then reads the rows. Anyone else gets no rows, as from the table. Ids only.
--
-- For the API's requests only. The worker's policy is a plain comparison, so the build of a report and the check
-- itself go on reading the table.

set role app_migrator;

create function app.report_opened_page_ids(p_case_id uuid, p_person_id uuid) returns setof uuid
  language plpgsql
  stable
  security definer
  set search_path = ''
as $$
begin
  if not coalesce(p_person_id = app.current_person_id()
                  and app.can_access_case(p_case_id, 'case.view_content'), false) then
    return;
  end if;
  return query
  select s.page_id
  from app.page_pictures_served s
  join app.pages p on p.id = s.page_id
  where s.person_id = p_person_id
    and p.bundle_id = (select c.bundle_id from app.cases c where c.id = p_case_id);
end
$$;

revoke all on function app.report_opened_page_ids(uuid, uuid) from public, anon, authenticated, app_worker;
grant execute on function app.report_opened_page_ids(uuid, uuid) to app_api;

reset role;
