-- 9031 foundation: the read policies of 0168-0170 and 0184 named `case.view`, which is not a case action
-- (docs/spec/permissions.md), so app_api saw no row of them and the blind-read gate could never open. They read with
-- `case.view_content`, as `focus_run_results` already does for its words. Idempotent.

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
      'alter policy %I on app.%I using (case_id in (select app.accessible_case_ids(''case.view_content'')))',
      t || '_view', t
    );
  end loop;
end
$do$;

reset role;
