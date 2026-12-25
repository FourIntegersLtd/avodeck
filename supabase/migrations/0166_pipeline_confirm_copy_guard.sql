-- 0166 pipeline: the database repeats that only someone with `page.confirm_duplicate` (the named expert) confirms a
-- copy (rule 9). The review policy still lets an assistant suggest a copy or bring one back (`page.review_duplicate`).

set role app_migrator;

create function app.page_analysis_confirm_guard() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if session_user = 'app_api' and new.duplicate_status = 'confirmed'
     and (tg_op = 'INSERT' or old.duplicate_status is distinct from 'confirmed')
     -- Until the matrix knows the action (9023) there is nothing to check: the guard may be live first.
     and app.case_action_allowed('page.confirm_duplicate', 'named_expert', 'owner', 'personal')
     and not app.can_access_bundle(new.bundle_id, 'page.confirm_duplicate') then
    raise exception using errcode = '42501', message = 'only the named expert confirms a copy';
  end if;
  return new;
end
$$;
revoke all on function app.page_analysis_confirm_guard() from public;
create trigger page_analysis_confirm_guard before insert or update on app.page_analysis
  for each row execute function app.page_analysis_confirm_guard();

reset role;
