-- 9030 foundation: the page versions, obligations, ledger and AI runs of focused review (0180 to 0182, 0184) join
-- app.case_purge_order(), just before `pages`, in the same place as `PURGE_ORDER` in
-- api/app/core/contracts/case_tables.py. Their foreign keys are `on delete restrict`, so each goes before what it
-- points at: transfers and dispositions, obligations, runs, then the versions. `focus_ai_reads`, which also names a text
-- version, comes earlier in the order already. Idempotent. Written in the last foundation range so no later fixed-list
-- replacement of the function can wipe it.

set role app_migrator;

do $do$
declare
  mine text[] := array[
    'page_review_obligation_transfers', 'page_review_dispositions', 'page_review_obligations',
    'focus_run_results', 'focus_run_events', 'focus_runs',
    'page_text_versions', 'page_source_versions', 'case_review_ledgers'
  ];
  rest text[];
  pos int;
  spliced text[];
begin
  select coalesce(array_agg(t order by n), '{}') into rest
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> all (mine);
  pos := array_position(rest, 'pages');
  spliced := rest[1:pos - 1] || mine || rest[pos:];
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    spliced
  );
end
$do$;

reset role;
