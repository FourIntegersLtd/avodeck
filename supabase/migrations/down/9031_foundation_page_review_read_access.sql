-- Undo 9031: the read policies name `case.view` again, as 0184 wrote them.
set role app_migrator;

do $do$
declare
  t text;
begin
  foreach t in array array[
    'focus_runs', 'focus_run_events'
  ] loop
    execute format(
      'alter policy %I on app.%I using (case_id in (select app.accessible_case_ids(''case.view'')))', t || '_view', t
    );
  end loop;
end
$do$;

reset role;
