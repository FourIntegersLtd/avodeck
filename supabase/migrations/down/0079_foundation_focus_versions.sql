-- Back to before 0079: remove the focus versions table.
set role app_migrator;
drop table if exists app.focus_versions cascade;
drop function if exists app.focus_versions_guard();
drop function if exists app.focus_newest_version(uuid);
reset role;
