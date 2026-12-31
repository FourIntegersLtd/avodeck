-- 0164 down: an entry being asked about has no answer, so it becomes `not_read`; its tries stay counted.

set role app_migrator;
set lock_timeout = '3s';

update app.focus_ai_reads set status = 'not_read' where status = 'asking';
alter table app.focus_ai_reads drop constraint if exists focus_ai_reads_status_check;
alter table app.focus_ai_reads add constraint focus_ai_reads_status_check check (status in ('read', 'not_read'));

reset lock_timeout;
reset role;
