-- 0239 reader: the size a focus spot check was meant to have, and the words found during it (decision 0048).
--
-- * `sample_size`: the rule the draw was made under (100 from now on; the pile itself may be smaller). Null means the
--   old rule of five, so no draw made before this migration is changed, topped up to the new size or reopened. It is
--   fixed once the draw is made.
-- * `words`: the expert's own words added while the check goes on, waiting to be applied together at its end, so one
--   check makes one new focus version, one sort and one fresh draw. They only grow. `words_applied_at` says when they
--   were handed to setup; after that they are closed. Never page text (rule 6).
-- * The guard (0234) also refuses adding an entry of the must-read core to a draw. One already drawn stays, whatever a
--   later sort says of it.
-- The named expert alone writes, as before (`focus_spot_checks` policies, 0231).

set role app_migrator;

alter table app.focus_spot_checks
  add column sample_size integer check (sample_size between 1 and 1000),
  add column words text[] not null default '{}'
    check (cardinality(words) <= 100 and array_position(words, null) is null),
  add column words_applied_at timestamptz;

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
    if new.sample_size is distinct from old.sample_size then
      raise exception 'the size of a draw is not changed' using errcode = 'check_violation';
    end if;
    if new.words[1:cardinality(old.words)] is distinct from old.words
       or (old.words_applied_at is not null
           and (new.words is distinct from old.words or new.words_applied_at is distinct from old.words_applied_at)) then
      raise exception 'a collected word is not changed or taken back' using errcode = 'check_violation';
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
         where (s.band <> 'none' or s.core)
           and not exists (select 1 from unnest(old.entry_ids) as o(id) where o.id = n.id)
      ) then
        raise exception 'that entry is not in the pile to draw from' using errcode = 'check_violation';
      end if;
    end if;
  end if;
  return new;
end
$$;

grant update (words, words_applied_at) on app.focus_spot_checks to app_api;

reset role;
