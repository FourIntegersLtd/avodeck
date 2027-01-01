-- Down 0244.

set role app_migrator;

create or replace function app.fact_resolution_settled(p_fact uuid, p_item text) returns boolean
  language sql stable
  set search_path = ''
as $$ select false $$;

drop table if exists app.late_fact_acknowledgements, app.fact_resolutions, app.region_dispositions,
  app.own_eyes_checks;
drop function if exists app.page_review_guard();
drop trigger if exists facts_result_version on app.facts;
drop function if exists app.facts_result_version();
alter table app.facts drop column if exists result_version;

reset role;
