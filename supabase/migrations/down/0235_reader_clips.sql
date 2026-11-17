-- 0235 down: remove the clips table.
set role app_migrator;
drop table if exists app.clips cascade;
drop function if exists app.clips_guard();
reset role;
