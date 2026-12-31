-- 0160 pipeline: a search has not looked at an entry whose words moved (rule 2, decision 0048).
--
-- * A search that cannot look now keeps what it looked at in an earlier sort of the same version. What it found in
--   words that moved is gone (0157), so the same trigger now also adds the entry to `missed_entry_ids` of each search
--   of the versions it was sorted for. The next sort that can look at it takes it out again.
-- * The numbers of the record are left to that sort, which the job that split the card queues in the same transaction.
-- * A record that names no missed entries (null) stays as it is.

set role app_migrator;

create or replace function app.entry_focus_drop_moved_evidence() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  held text[] := '{}';
begin
  if new.page_id = old.page_id then
    held := array(
      select w.word_id from app.ocr_words w where w.page_id = new.page_id and w.n between new.first_n and new.last_n
    );
  end if;
  delete from app.entry_focus_raises where entry_id = new.id and not (word_ids <@ held);
  update app.entry_focus_scores s
     set matched = coalesce(
       (select jsonb_agg(m.place order by m.at)
          from jsonb_array_elements(s.matched) with ordinality as m(place, at)
         where not exists (
           select 1 from jsonb_array_elements_text(m.place -> 'word_ids') as w(id) where not (w.id = any (held))
         )),
       '[]'::jsonb)
   where s.entry_id = new.id and s.matched <> '[]'::jsonb;
  update app.focus_route_runs r
     set missed_entry_ids = r.missed_entry_ids || new.id
   where r.missed_entry_ids is not null and not (new.id = any (r.missed_entry_ids))
     and r.focus_version_id in (select s.focus_version_id from app.entry_focus_scores s where s.entry_id = new.id);
  return null;
end
$$;

reset role;
