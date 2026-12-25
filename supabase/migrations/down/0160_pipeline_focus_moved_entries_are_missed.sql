-- Back to before 0160: a moved entry is no longer added to the entries a search missed. Those added stay.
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
  return null;
end
$$;
reset role;
