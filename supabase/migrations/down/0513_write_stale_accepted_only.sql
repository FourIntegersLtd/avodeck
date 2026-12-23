-- Down for 0513 write: suggested and dismissed points go stale again (0504). Points already kept stay as they are.
set role app_migrator;
create or replace function app.write_mark_stale() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  update app.points set status = 'stale'
   where fact_id = new.id and status <> 'stale';
  update app.witness_claims set status = 'stale'
   where case_id = new.case_id and new.id = any (fact_ids) and status <> 'stale';
  return null;
end
$$;
reset role;
