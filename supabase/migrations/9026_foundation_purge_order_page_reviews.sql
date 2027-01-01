-- 9026 foundation: the reader's page-review events (0244) join app.case_purge_order() before the facts, regions and
-- pages they name, as in `PURGE_ORDER` (api/app/core/contracts/case_tables.py). Idempotent.

set role app_migrator;

do $do$
declare
  mine text[] := array['late_fact_acknowledgements', 'fact_resolutions', 'region_dispositions', 'own_eyes_checks'];
  rest text[];
  pos int;
begin
  select coalesce(array_agg(t order by n), '{}') into rest
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> all (mine);
  pos := array_position(rest, 'fact_possible_duplicates');
  rest := rest[1:pos - 1] || mine || rest[pos:];
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    rest
  );
end
$do$;

reset role;
