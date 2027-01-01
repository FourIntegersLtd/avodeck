-- 0189 pipeline: "Try again" may put back a failed `compare_copies` or `reconcile_review` (follows 0188). Housekeeping
-- does not queue either again after a failure, so without this a case could stay unsigned for good. The cap of 0144
-- holds for them too.

set role app_migrator;

create or replace function app.pipeline_retry_action(p_kind text) returns text
  language sql stable security definer set search_path = ''
as $$
  select a.action from app.job_kind_actions a
   where a.kind = p_kind and p_kind in ('scan_document', 'process_bundle', 'process_pages', 'reprocess_case',
     'compare_copies', 'reconcile_review')
$$;

reset role;
