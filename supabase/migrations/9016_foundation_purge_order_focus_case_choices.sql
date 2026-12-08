-- 9016 foundation: `focus_case_choices` (0087) joins app.case_purge_order(), just before `case_subject_identity`, in the
-- same place as `PURGE_ORDER` in api/app/core/contracts/case_tables.py. Idempotent. Written in the last foundation
-- range because 0087 splices the table in, but the fixed-list replacements 0499, 0599, 0699 and 0799 run after it on a
-- fresh database and drop it again; no later fixed-list replacement can wipe this one.

set role app_migrator;

do $do$
declare
  mine text[] := array['focus_case_choices'];
  rest text[];
  pos int;
  spliced text[];
begin
  select coalesce(array_agg(t order by n), '{}') into rest
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> all (mine);
  pos := coalesce(array_position(rest, 'case_subject_identity'), array_position(rest, 'case_subject_keys'));
  if pos is null then
    raise exception 'case_subject_keys is not in the purge order';
  end if;
  spliced := rest[1:pos - 1] || mine || rest[pos:];
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    spliced
  );
end
$do$;

reset role;
