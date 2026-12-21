-- 0236 down: back to the 0228 function (which fails when a page with a typed transcription or a change is removed).

set role app_migrator;

create or replace function app.reader_history_append_only() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  if tg_op = 'DELETE' and (
       not exists (select 1 from app.pages p where p.id = old.page_id)
       or (tg_table_name = 'fact_flag_history'
           and not exists (select 1 from app.facts f where f.id = old.fact_id))) then
    return old;
  end if;
  perform app.refuse(format('%s is append-only', tg_table_name));
  return null;
end
$$;

reset role;
