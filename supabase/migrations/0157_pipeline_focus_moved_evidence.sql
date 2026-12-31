-- 0157 pipeline: evidence of a focused review does not stay on an entry whose words moved away (rule 2, decision 0048).
--
-- * When a card is split, the first piece keeps its entry id with fewer words. What a search found in the words that
--   left (`entry_focus_raises`, every search and version, and the places in `entry_focus_scores.matched`) is removed
--   from it in the same statement. A raise that cites no words is about the entry and stays.
-- * The pile, the score and the must-read core are not touched: nothing is hidden before the entry is searched again,
--   which the job that split the card queues in the same transaction.
-- * It is a trigger, like those of 0155 and 0156, so no way of changing an entry can leave a stale citation behind.

set role app_migrator;

create function app.entry_focus_drop_moved_evidence() returns trigger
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
  return null;
end
$$;
revoke execute on function app.entry_focus_drop_moved_evidence() from public;

create trigger record_entries_drop_moved_evidence after update of page_id, first_n, last_n on app.record_entries
  for each row
  when ((old.page_id, old.first_n, old.last_n) is distinct from (new.page_id, new.first_n, new.last_n))
  execute function app.entry_focus_drop_moved_evidence();

reset role;
