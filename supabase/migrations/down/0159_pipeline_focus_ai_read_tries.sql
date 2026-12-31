-- Back to before 0159: how often an entry was asked about is not kept, so every sort asks again.
set role app_migrator;
alter table app.focus_ai_reads drop column if exists times_asked;
reset role;
