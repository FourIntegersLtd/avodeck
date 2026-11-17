-- 0083 foundation: the version guard's helper is no longer callable by the API (decision 0039, rule 9).
--
-- `app.focus_newest_version` (0079) is SECURITY DEFINER and answers for any case, and the default grants (0000) let
-- app_api run it, so the API role could learn whether another case has a focus. Only the guard trigger uses it. The
-- guard ran as the caller, which is why it needed that grant; it now runs as its owner (security definer), so the
-- helper is revoked from everyone but the owner. Confirming a focus still numbers versions one after the last, and
-- a refusal is still row-level security's for someone who cannot see the case.

set role app_migrator;

create or replace function app.focus_versions_guard() returns trigger
  language plpgsql
  security definer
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

revoke execute on function app.focus_newest_version(uuid) from public, app_api, app_worker;
revoke execute on function app.focus_versions_guard() from public, app_api, app_worker;

reset role;
