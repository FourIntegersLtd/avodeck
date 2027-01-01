-- Undo 9031: the read policies name `case.view` again, as 0168-0170 and 0184 wrote them.
set role app_migrator;

do $do$
declare
  t text;
begin
  foreach t in array array[
    'page_source_versions', 'page_text_versions', 'page_review_obligations', 'page_review_obligation_transfers',
    'page_review_dispositions', 'case_review_ledgers', 'focus_runs', 'focus_run_events'
  ] loop
    execute format(
      'alter policy %I on app.%I using (case_id in (select app.accessible_case_ids(''case.view'')))', t || '_view', t
    );
  end loop;
end
$do$;

reset role;
