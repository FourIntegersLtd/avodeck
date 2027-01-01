-- 9024 foundation: `stage_timings` (0168) joins app.case_purge_order(), just before `focus_ai_reads`, in the
-- same place as `PURGE_ORDER` in api/app/core/contracts/case_tables.py. Idempotent.
-- A trigger also removes the rows when the case is marked `deleted`: a worker's insert that was still open while the
-- purge deleted them holds a share lock on the case, so the marking waits for it and this then takes its row.
-- Written in the last foundation range so no later fixed-list replacement of the function can wipe it.

set role app_migrator;
-- Locks app.cases: give up rather than queue every case write behind this; then run it again.
set lock_timeout = '3s';

do $do$
declare
  mine text[] := array['stage_timings'];
  rest text[];
  pos int;
  spliced text[];
begin
  select coalesce(array_agg(t order by n), '{}') into rest
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> all (mine);
  pos := array_position(rest, 'focus_ai_reads');
  spliced := rest[1:pos - 1] || mine || rest[pos:];
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    spliced
  );
end
$do$;

create or replace function app.drop_deleted_case_timings() returns trigger
  language plpgsql
  security definer
  set search_path = ''
as $$
begin
  delete from app.stage_timings where case_id = new.id;
  return null;
end
$$;
revoke all on function app.drop_deleted_case_timings() from public;

drop trigger if exists cases_drop_stage_timings on app.cases;
create trigger cases_drop_stage_timings after update of status on app.cases
  for each row when (new.status = 'deleted') execute function app.drop_deleted_case_timings();

reset lock_timeout;
reset role;
