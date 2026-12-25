-- Back to before 0156: remove the AI read's answers and its job kind. What it raised stays in `entry_focus_raises`.
set role app_migrator;
delete from app.job_kind_actions where kind = 'read_focus_entries';
drop trigger if exists record_entries_drop_stale_ai_read on app.record_entries;
drop table if exists app.focus_ai_reads cascade;
drop function if exists app.focus_ai_reads_drop_stale();
reset role;
