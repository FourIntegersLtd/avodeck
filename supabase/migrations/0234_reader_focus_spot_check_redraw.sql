-- 0234 reader: the draw of a focus spot check may be re-drawn (decision 0039).
-- The pipeline cuts a page's entries again (a split or a replacement) and a page can be set aside, so a drawn entry can
-- stop existing or stop being readable. The named expert's request then replaces it (or shrinks the draw), so the
-- stored `entry_ids` must be changeable. What stays fixed: the case, the version and the seed; an answer is never
-- changed or taken back, and an entry that has an answer stays drawn (the loop below still checks every answered
-- entry is in `entry_ids`).
--
-- The database holds the rest of the invariant itself, so that a role holding update on `entry_ids` cannot make the
-- spot check count as done by shortening the draw: an unanswered entry whose row still exists on a page that is not
-- set aside stays drawn; an id added to the draw is a record entry of this case, and is not sorted for this version
-- into a pile other than "not matched" (an entry with no score yet is allowed: it is not in any other pile).
-- The function runs as definer with a pinned search path, like the other focus guards, so row-level security cannot
-- hide an entry or a page from it (a row the caller cannot see never reads as "gone").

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
    if new.entry_ids is distinct from old.entry_ids then
      if array_position(new.entry_ids, null) is not null then
        raise exception 'a draw holds entries only' using errcode = 'check_violation';
      end if;
      if exists (
        select 1
          from unnest(old.entry_ids) as o(id)
          join app.record_entries e on e.id = o.id
          join app.cases c on c.bundle_id = e.bundle_id and c.id = new.case_id
          join app.pages p on p.id = e.page_id
         where not p.quarantined
           and not exists (select 1 from unnest(new.entry_ids) as n(id) where n.id = o.id)
      ) then
        raise exception 'an entry that can still be read stays drawn' using errcode = 'check_violation';
      end if;
      if exists (
        select 1
          from unnest(new.entry_ids) as n(id)
         where not exists (select 1 from unnest(old.entry_ids) as o(id) where o.id = n.id)
           and not exists (
             select 1
               from app.record_entries e
               join app.cases c on c.bundle_id = e.bundle_id
              where e.id = n.id and c.id = new.case_id
           )
      ) then
        raise exception 'that entry is not one of this case' using errcode = 'check_violation';
      end if;
      if exists (
        select 1
          from unnest(new.entry_ids) as n(id)
          join app.entry_focus_scores s on s.entry_id = n.id and s.focus_version_id = new.focus_version_id
         where s.band <> 'none'
           and not exists (select 1 from unnest(old.entry_ids) as o(id) where o.id = n.id)
      ) then
        raise exception 'that entry is not in the pile that did not match' using errcode = 'check_violation';
      end if;
    end if;
  end if;
  return new;
end
$$;

grant update (entry_ids) on app.focus_spot_checks to app_api;

reset role;
