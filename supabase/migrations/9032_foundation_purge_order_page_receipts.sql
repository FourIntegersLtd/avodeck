-- 9032 foundation: the receipts of page pictures (`page_pictures_served`, rebuilt with a case_id by 0250) join
-- app.case_purge_order() just before the picture versions they name, in the same place as `PURGE_ORDER` in
-- api/app/core/contracts/case_tables.py. Idempotent. In the last foundation range, so no later fixed-list replacement
-- of the function can wipe it. (9031 was in use on another branch.)

set role app_migrator;

do $do$
declare
  rest text[];
  pos int;
  spliced text[];
begin
  select coalesce(array_agg(t order by n), '{}') into rest
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> 'page_pictures_served';
  pos := array_position(rest, 'page_source_versions');
  spliced := rest[1:pos - 1] || array['page_pictures_served'] || rest[pos:];
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    spliced
  );
end
$do$;

reset role;
