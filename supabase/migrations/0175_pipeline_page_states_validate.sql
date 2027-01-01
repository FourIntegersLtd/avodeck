-- 0175 pipeline: the checks 0169 and 0170 added without reading the tables now hold for every stored row, after
-- the 0173 backfill. Validating holds only a lock that readers and writers do not wait for.

set role app_migrator;
set lock_timeout = '3s';

alter table app.pages validate constraint pages_state_check;
alter table app.pages validate constraint pages_state_reason_check;
alter table app.pages validate constraint pages_failed_has_a_reason;
alter table app.cases validate constraint cases_processing_state_check;
alter table app.facts validate constraint facts_occurrence_id_check;
alter table app.facts validate constraint facts_entry_anchor_check;
alter table app.facts validate constraint facts_field_word_ids_check;
alter table app.facts validate constraint facts_alternate_word_ids_check;
alter table app.facts validate constraint facts_conflict_word_ids_check;
alter table app.facts validate constraint facts_needs_resolution_check;

reset lock_timeout;
reset role;
