-- Down 0189: "Try again" is back to the four processing kinds of 0144.

set role app_migrator;

create or replace function app.pipeline_retry_action(p_kind text) returns text
  language sql stable security definer set search_path = ''
as $$
  select a.action from app.job_kind_actions a
   where a.kind = p_kind and p_kind in ('scan_document', 'process_bundle', 'process_pages', 'reprocess_case')
$$;

reset role;
