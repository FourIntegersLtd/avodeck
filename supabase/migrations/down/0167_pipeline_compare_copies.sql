-- 0167 down: the sweep's function, its index and the job kind go. Jobs already queued stay as they are.

set role app_migrator;

drop function if exists app.pipeline_queue_copy_compare(text, text);
drop index if exists app.page_analysis_compared_without_hash;
drop index if exists app.jobs_compare_copies;
delete from app.job_kind_actions where kind = 'compare_copies';

reset role;
