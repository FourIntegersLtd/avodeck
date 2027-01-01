-- Down 0169.

set role app_migrator;

drop trigger if exists cases_processing_state_guard on app.cases;
drop function if exists app.cases_processing_state_guard();
alter table app.cases drop column if exists processing_state;
drop trigger if exists pages_state_guard on app.pages;
drop function if exists app.pages_state_guard();
drop function if exists app.page_state_from_data(uuid);
alter table app.pages
  drop constraint if exists pages_failed_has_a_reason,
  drop column if exists state,
  drop column if exists state_reason,
  drop column if exists state_changed_at;

reset role;
