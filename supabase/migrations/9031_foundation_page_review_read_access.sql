-- 9031 foundation: the read policies of `focus_runs` and `focus_run_events` (0184) name `case.view`, which is not a case
-- action (docs/spec/permissions.md), so app_api sees no row of them. They read with `case.view_content`, as the other
-- review tables do. Drop this file once 0184 says so itself. Idempotent.

set role app_migrator;

do $do$
declare
  t text;
begin
  foreach t in array array[
    'focus_runs', 'focus_run_events'
  ] loop
    execute format(
      'alter policy %I on app.%I using (case_id in (select app.accessible_case_ids(''case.view_content'')))',
      t || '_view', t
    );
  end loop;
end
$do$;

reset role;
