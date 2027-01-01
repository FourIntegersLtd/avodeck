-- 9025 foundation: the P2s tables (0170) join app.case_purge_order(), in the same places as `PURGE_ORDER` in
-- api/app/core/contracts/case_tables.py: the duplicate pairs before `facts`, the lane results before `ocr_words`,
-- the revisions before `case_processing`. The two page tables also join the purge's list of tables that belong to a
-- bundle; the body of `purge_case_rows` is 9021's with those two names added. Idempotent.

set role app_migrator;

do $do$
declare
  mine text[] := array['fact_possible_duplicates', 'page_stage_results', 'page_regions', 'processing_revisions'];
  rest text[];
  pos int;
begin
  select coalesce(array_agg(t order by n), '{}') into rest
    from unnest(app.case_purge_order()) with ordinality as u (t, n) where t <> all (mine);
  pos := array_position(rest, 'facts');
  rest := rest[1:pos - 1] || array['fact_possible_duplicates'] || rest[pos:];
  pos := array_position(rest, 'ocr_words');
  rest := rest[1:pos - 1] || array['page_stage_results', 'page_regions'] || rest[pos:];
  pos := array_position(rest, 'case_processing');
  rest := rest[1:pos - 1] || array['processing_revisions'] || rest[pos:];
  execute format(
    'create or replace function app.case_purge_order() returns text[] language sql immutable parallel safe'
    ' set search_path = '''' as $f$ select %L::text[] $f$',
    rest
  );
end
$do$;

create or replace function app.purge_case_rows(p_case_id uuid) returns jsonb
  language plpgsql
  security definer
  set search_path = ''
as $$
declare
  t text;
  n bigint;
  counts jsonb := '{}';
  bundle uuid;
  bundle_shared boolean;
begin
  -- PV-20: the exemption the guards honour is this marker, which no app role can write (0075), not the setting.
  insert into app.case_purge_marks (purged_case, xid) values (p_case_id, txid_current())
    on conflict (purged_case) do update set xid = excluded.xid;
  perform set_config('app.purging_case_id', p_case_id::text, true);  -- now read only by the lock-order triggers
  select bundle_id into bundle from app.cases where id = p_case_id;
  bundle_shared := bundle is not null and exists (
    select 1 from app.cases c where c.bundle_id = bundle and c.id <> p_case_id and c.status <> 'deleted'
  );
  foreach t in array app.case_purge_order() loop
    continue when t in ('cases', 'case_keys', 'bundles') or to_regclass('app.' || t) is null;
    if t in ('ocr_words', 'page_analysis', 'page_embeddings', 'entry_embeddings', 'record_entries', 'document_parts',
             'document_scans', 'exhibits', 'pages', 'documents',
             'page_stage_results', 'page_regions') then
      if bundle_shared then
        n := 0;  -- another live case still reads this bundle; its page data stays
      else
        execute format('delete from app.%I where bundle_id = $1', t) using bundle;
        get diagnostics n = row_count;
      end if;
    else
      execute format('delete from app.%I where case_id = $1', t) using p_case_id;
      get diagnostics n = row_count;
    end if;
    counts := counts || jsonb_build_object(t, n);
  end loop;
  perform set_config('app.purging_case_id', '', true);
  delete from app.case_purge_marks where purged_case = p_case_id;

  -- BG-14, audit 12 D1f: the case's finished queue rows (ids only, but a deleted case leaves nothing). A row still
  -- being worked, the delete's own, is removed with the other tombstones by `app.prune_queue_rows`.
  perform app.purge_case_queue_rows(p_case_id);

  update app.cases set status = 'deleted', label = null, subject_status = null, party_role = null,
    instructing_party_type = null, court_track = null, court_number = null, due_date = null, period_start = null,
    period_end = null, stage = null
  where id = p_case_id
    and (status, label, subject_status, party_role, instructing_party_type, court_track, court_number, due_date,
         period_start, period_end, stage)
        is distinct from ('deleted', null, null, null, null, null, null, null, null, null, null);
  get diagnostics n = row_count;
  if n > 0 then
    insert into app.audit_log (case_id, action, target) values (p_case_id, 'case.purged', 'case:' || p_case_id::text);
  end if;
  insert into app.deletion_ledger (case_id) values (p_case_id) on conflict (case_id) do nothing;
  return counts;
end
$$;

reset role;
