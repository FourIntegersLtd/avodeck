-- Down for 0088: every queued row goes back to the case lock, and the table is dropped.

set role app_migrator;

drop trigger procrastinate_jobs_lock_scope on procrastinate.procrastinate_jobs;
drop function app.queue_lock_scope();
update procrastinate.procrastinate_jobs set lock = 'case:' || (args ->> 'case_id')
 where lock like 'case:%:%' and status in ('todo', 'doing');
drop table app.job_lock_scopes;

reset role;
