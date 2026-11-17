-- 0234 reader: the draw of a focus spot check may be re-drawn (decision 0039).
-- The pipeline cuts a page's entries again (a split or a replacement) and a page can be set aside, so a drawn entry can
-- stop existing or stop being readable. The named expert's request then replaces it (or shrinks the draw), so the
-- stored `entry_ids` must be changeable. What stays fixed: the case, the version and the seed; an answer is never
-- changed or taken back, and an entry that has an answer stays drawn (the loop below still checks every answered
-- entry is in `entry_ids`).

set role app_migrator;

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
    if new.case_id <> old.case_id or new.focus_version_id <> old.focus_version_id or new.seed <> old.seed then
      raise exception 'a draw is not changed' using errcode = 'check_violation';
    end if;
    if not (new.answers @> old.answers) then
      raise exception 'an answer is not changed or taken back' using errcode = 'check_violation';
    end if;
  end if;
  return new;
end
$$;

grant update (entry_ids) on app.focus_spot_checks to app_api;

reset role;
