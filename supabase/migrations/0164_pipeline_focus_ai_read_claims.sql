-- 0164 pipeline: an entry says that the AI read is asking about it (decision 0048, T-07d).
--
-- * `asking`: a job counted a try in `times_asked` and stored this before it called the model, so another job on the
--   case does not ask about the entry at the same time, and a job that dies has still used the try it may have paid
--   for. It holds no grade, so like `not_read` it is counted as not covered.
-- * It ends as `read` or `not_read` when the job stores what came back. When the job died it stays, and the next job
--   takes the entry over while a try is left.

set role app_migrator;
set lock_timeout = '3s';

alter table app.focus_ai_reads drop constraint if exists focus_ai_reads_status_check;
alter table app.focus_ai_reads add constraint focus_ai_reads_status_check
  check (status in ('asking', 'read', 'not_read'));

reset lock_timeout;
reset role;
