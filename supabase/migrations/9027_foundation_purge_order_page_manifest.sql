-- 9027 foundation: the signed page manifests (0623) join app.case_purge_order() before the report snapshots and
-- versions they name, as in `PURGE_ORDER` (api/app/core/contracts/case_tables.py). Idempotent.

set role app_migrator;

do $do$
declare
  mine text[] := array['report_page_manifests'];
  rest text[];
  pos int;
begin
  select coalesce(array_agg(t order by n), '{}') into rest
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> all (mine);
  pos := array_position(rest, 'report_snapshots');
  rest := rest[1:pos - 1] || mine || rest[pos:];
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    rest
  );
end
$do$;

reset role;
