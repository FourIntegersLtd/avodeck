-- 0234 down: the draw is fixed again.
set role app_migrator;

revoke update (entry_ids) on app.focus_spot_checks from app_api;

create or replace function app.focus_spot_checks_guard() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  k text;
  v jsonb;
begin
  if not exists (
    select 1 from app.focus_versions fv where fv.id = new.focus_version_id and fv.case_id = new.case_id
  ) then
    raise exception 'focus version belongs to another case' using errcode = 'check_violation';
  end if;
  for k, v in select * from jsonb_each(new.answers) loop
    if v not in ('"relevant"'::jsonb, '"not_relevant"'::jsonb) then
      raise exception 'an answer is relevant or not_relevant' using errcode = 'check_violation';
    end if;
    if not (k = any (select e::text from unnest(new.entry_ids) as e)) then
      raise exception 'that entry was not drawn' using errcode = 'check_violation';
    end if;
  end loop;
  if tg_op = 'UPDATE' then
    if new.case_id <> old.case_id or new.focus_version_id <> old.focus_version_id or new.seed <> old.seed
       or new.entry_ids <> old.entry_ids then
      raise exception 'a draw is not changed' using errcode = 'check_violation';
    end if;
    if not (new.answers @> old.answers) then
      raise exception 'an answer is not changed or taken back' using errcode = 'check_violation';
    end if;
  end if;
  return new;
end
$$;

reset role;
