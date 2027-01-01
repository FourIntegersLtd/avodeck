-- Anyone who can read a page may record their own look at its picture (ADR 0050). The page must not change
-- meanwhile, but `for share` under row-level security skips rows the person may not update, so it is taken here as
-- the owner, limited to pages the person can see.
set role app_migrator;
set lock_timeout = '3s';

create function app.hold_page_to_look(p_page uuid) returns void
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  perform 1 from app.pages p
    where p.id = p_page and app.can_access_bundle(p.bundle_id, 'case.view_content')
    for share;
end
$$;
revoke all on function app.hold_page_to_look(uuid) from public, app_worker;
grant execute on function app.hold_page_to_look(uuid) to app_api;

reset lock_timeout;
reset role;
