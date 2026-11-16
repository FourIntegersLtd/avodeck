-- Back to before 0082: a term no longer records that a reword took it away.
set role app_migrator;
alter table app.focus_terms drop column if exists retired;
reset role;
