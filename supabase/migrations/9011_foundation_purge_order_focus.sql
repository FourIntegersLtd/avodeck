-- 9011 foundation: `focus_versions`, `focus_terms` and `focus_issues` (0077-0079) join app.case_purge_order(), just
-- before `questions`, in the same place as `PURGE_ORDER` in api/app/core/contracts/case_tables.py. A term references
-- its issue, so terms go first. Idempotent. Written in the last foundation range so no later fixed-list replacement
-- of the function can wipe it.

set role app_migrator;

do $do$
declare
  mine text[] := array['focus_versions', 'focus_terms', 'focus_issues'];
  rest text[];
  pos int;
  spliced text[];
begin
  select coalesce(array_agg(t order by n), '{}') into rest
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> all (mine);
  pos := array_position(rest, 'questions');
  spliced := rest[1:pos - 1] || mine || rest[pos:];
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    spliced
  );
end
$do$;

reset role;
