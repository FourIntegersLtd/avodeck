-- Down 9027.

set role app_migrator;

do $do$
declare
  mine text[] := array['report_page_manifests'];
  rest text[];
begin
  select coalesce(array_agg(t order by n), '{}') into rest
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> all (mine);
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    rest
  );
end
$do$;

reset role;
