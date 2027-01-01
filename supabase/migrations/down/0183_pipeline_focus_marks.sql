-- 0183 down: the measurements go with their tables.

set role app_migrator;

drop table if exists app.focus_batch_usage;
drop table if exists app.focus_job_marks;

reset role;
