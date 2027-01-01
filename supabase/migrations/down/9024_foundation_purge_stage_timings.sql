-- Undo 9024: remove stage_timings from app.case_purge_order().
set role app_migrator;

drop trigger if exists cases_drop_stage_timings on app.cases;
drop function if exists app.drop_deleted_case_timings();

do $do$
declare
  mine text[] := array['stage_timings'];
  spliced text[];
begin
  select coalesce(array_agg(t order by n), '{}') into spliced
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> all (mine);
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    spliced
  );
end
$do$;

reset role;
