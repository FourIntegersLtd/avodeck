-- 0236 reader: a case can be deleted after its expert typed out a page or changed a page's marks.
-- `app.reader_history_append_only` (0228) read `old.fact_id` for all three history tables, but only
-- `fact_flag_history` has that column, so removing a page with a `page_transcriptions` or `page_changes` row
-- failed and the purge of the case with it. The column is now read only for the table that has it. What may be
-- removed is unchanged: a row whose page is gone, or a flag's history whose fact is gone.

set role app_migrator;

create or replace function app.reader_history_append_only() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if tg_op = 'DELETE' then
    if not exists (select 1 from app.pages p where p.id = old.page_id) then
      return old;
    end if;
    if tg_table_name = 'fact_flag_history' then
      if not exists (select 1 from app.facts f where f.id = old.fact_id) then
        return old;
      end if;
    end if;
  end if;
  perform app.refuse(format('%s is append-only', tg_table_name));
  return null;
end
$$;

reset role;
