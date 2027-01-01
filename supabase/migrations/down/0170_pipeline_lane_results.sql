-- Down 0170.

set role app_migrator;

drop table if exists app.fact_possible_duplicates, app.page_regions, app.page_stage_results, app.processing_revisions;
drop function if exists app.fact_possible_duplicates_guard();
drop function if exists app.page_regions_guard();
drop function if exists app.page_child_bundle();
drop function if exists app.processing_revisions_guard();
drop function if exists app.record_page_moves(uuid[]);
drop function if exists app.record_region_changes(uuid[]);
drop trigger if exists facts_revision_lock on app.facts;
drop trigger if exists pages_revision_lock on app.pages;
drop function if exists app.job_revision_lock();
drop function if exists app.lock_bundle_revisions();
drop trigger if exists facts_resolution_guard on app.facts;
drop function if exists app.facts_resolution_guard();
drop function if exists app.fact_resolution_settled(uuid, text);
alter table app.facts
  drop column if exists occurrence_id,
  drop column if exists entry_anchor,
  drop column if exists field_word_ids,
  drop column if exists alternate_word_ids,
  drop column if exists conflict_word_ids,
  drop column if exists answer_ids,
  drop column if exists needs_resolution;
drop function if exists app.is_field_word_ids(jsonb, boolean);
drop function if exists app.are_word_ids(jsonb);
drop function if exists app.is_word_id(text);

reset role;
