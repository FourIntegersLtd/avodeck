-- 0184 down: the runs, their events and their results go.

set role app_migrator;

alter table app.page_review_obligations drop constraint if exists page_review_obligations_run_fk;
drop table if exists app.focus_run_results;
drop table if exists app.focus_run_events;
drop table if exists app.focus_runs;
drop function if exists app.focus_run_version_in_case();

reset role;
