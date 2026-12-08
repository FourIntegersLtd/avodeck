-- Down for 0391 setup: remove the focus settings table and take it out of the purge order.
set role app_migrator;

do $do$
declare
  kept text[];
begin
  select coalesce(array_agg(t order by n), '{}') into kept
    from unnest(app.case_purge_order()) with ordinality as u (t, n)
    where t <> all (array['focus_settings']);
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    kept
  );
end
$do$;

drop table if exists app.focus_settings;
drop function if exists app.focus_settings_touch();

reset role;
