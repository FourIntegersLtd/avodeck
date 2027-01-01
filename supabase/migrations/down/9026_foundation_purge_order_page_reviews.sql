-- Down 9026.

set role app_migrator;

do $do$
declare
  mine text[] := array['late_fact_acknowledgements', 'fact_resolutions', 'region_dispositions', 'own_eyes_checks'];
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
