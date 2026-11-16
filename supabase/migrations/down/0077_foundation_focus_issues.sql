-- Back to before 0077: remove the focus issues table.
set role app_migrator;
drop table if exists app.focus_issues cascade;
drop function if exists app.focus_issues_guard();
reset role;
