-- 0231 down: remove the spot-check table.
set role app_migrator;
drop table if exists app.focus_spot_checks cascade;
drop function if exists app.focus_spot_checks_guard();
reset role;
