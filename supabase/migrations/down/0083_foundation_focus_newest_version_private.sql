-- Back to before 0083: the guard runs as the caller again and the API role may run the helper.
set role app_migrator;
create or replace function app.focus_versions_guard() returns trigger
  language plpgsql
  set search_path = ''
as $$
begin
  if tg_op = 'INSERT' then
    perform pg_advisory_xact_lock(hashtextextended('focus_versions:' || new.case_id::text, 0));
    if new.version <> app.focus_newest_version(new.case_id) + 1 then
      perform app.refuse('a focus version is numbered one after the last');
    end if;
    return new;
  end if;
  if tg_op = 'DELETE' and app.case_is_purging(old.case_id) then
    return old;
  end if;
  perform app.refuse('a confirmed focus version never changes');
  return null;
end
$$;
grant execute on function app.focus_newest_version(uuid) to app_api, app_worker;
grant execute on function app.focus_versions_guard() to app_api, app_worker;
reset role;
