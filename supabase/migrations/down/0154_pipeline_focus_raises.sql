-- Back to before 0154: remove the raises, the run records and the core columns. The piles stay.
set role app_migrator;
drop table if exists app.entry_focus_raises cascade;
drop table if exists app.focus_route_runs cascade;
drop function if exists app.focus_route_runs_same_case();
alter table app.entry_focus_scores
  drop constraint if exists entry_focus_scores_core_has_a_reason,
  drop column if exists core_reason,
  drop column if exists core;
reset role;
