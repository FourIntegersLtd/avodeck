-- Back to before 0168: remove the stage timings.
set role app_migrator;
drop table if exists app.stage_timings cascade;
reset role;
