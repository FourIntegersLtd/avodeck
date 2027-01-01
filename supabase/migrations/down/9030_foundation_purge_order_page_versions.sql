-- Undo 9030: remove the page review tables from app.case_purge_order().
set role app_migrator;

do $do$
declare
  mine text[] := array[
    'page_pictures_served', 'page_review_obligation_transfers', 'page_review_dispositions', 'page_review_obligations',
    'focus_run_results', 'focus_run_events', 'focus_runs',
    'page_text_versions', 'page_source_versions', 'case_review_ledgers'
  ];
  spliced text[];
begin
  select coalesce(array_agg(t order by n), '{}') into spliced
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> all (mine);
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    spliced
  );
end
$do$;

reset role;
