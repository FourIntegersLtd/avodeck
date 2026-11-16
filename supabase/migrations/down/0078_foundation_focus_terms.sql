-- Back to before 0078: remove the focus terms table.
set role app_migrator;
drop table if exists app.focus_terms cascade;
drop function if exists app.focus_terms_guard();
reset role;
